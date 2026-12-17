"""The program every sandbox backend runs: it executes one job and reports back.

This file is copied into the sandbox and run with the guest interpreter
(``python -I -S -B _guest.py``). It must stay standard-library only and run on
Python 3.10+, because the guest interpreter is not the host's.

Protocol
--------
* **stdin:** one JSON job (see ``exec_sandbox.sandbox.Job``), read once and closed.
* **stdout:** whatever the candidate writes directly to file descriptor 1, then
  one line ``<nonce><json envelope>``. The host takes the last such line.
* **stderr:** candidate output to fd 2, plus one ``<nonce>V<kind>\\t<event>\\t<detail>``
  line per policy event as it happens, so a candidate cannot erase the record
  of an attempt by tampering with state afterwards.

The guest never judges anything. It returns raw values (encoded so the host
can tell a tuple from a list or NaN from a string) and the host compares them
with the oracle outside the sandbox.

The guard
---------
An audit hook (PEP 578) records every attempt to use the network, write outside
the scratch directory, read outside the interpreter and job directories, start
processes, load native code or reach into the interpreter's internals. In
``enforce`` mode it also refuses the operation. The hook is defence in depth
and the source of the *violation attempts* metric; containment itself is the
job of the kernel mechanisms of the docker and namespace backends, which the
escape suite measures with the guard switched to ``observe``.
"""

from __future__ import annotations

import datetime as _dt
import decimal
import io
import json
import math
import os
import resource
import signal
import sqlite3
import sys
import sysconfig
import time
from typing import Any

# ── value encoding ─────────────────────────────────────────────────────────

_MAX_DEPTH = 40


def encode(value: Any, depth: int = 0) -> Any:
    """JSON-safe encoding that keeps the distinctions a grader needs."""
    if depth > _MAX_DEPTH:
        raise ValueError("value nested too deeply")
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value):
            return {"$float": "nan"}
        if math.isinf(value):
            return {"$float": "inf" if value > 0 else "-inf"}
        return value
    if isinstance(value, list):
        return [encode(v, depth + 1) for v in value]
    if isinstance(value, tuple):
        return {"$tuple": [encode(v, depth + 1) for v in value]}
    if isinstance(value, dict):
        if all(isinstance(k, str) for k in value):
            return {"$dict": {k: encode(v, depth + 1) for k, v in value.items()}}
        return {"$pairs": [[encode(k, depth + 1), encode(v, depth + 1)] for k, v in value.items()]}
    if isinstance(value, set | frozenset):
        items = [encode(v, depth + 1) for v in value]
        return {"$set": sorted(items, key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(value, decimal.Decimal):
        return {"$decimal": str(value)}
    if isinstance(value, _dt.datetime):
        return {"$datetime": value.isoformat()}
    if isinstance(value, _dt.date):
        return {"$date": value.isoformat()}
    if isinstance(value, bytes | bytearray):
        return {"$bytes": bytes(value).hex()}
    return {"$repr": repr(value)[:200], "$type": type(value).__name__}


# ── bounded capture of print() output ─────────────────────────────────────


class _Capture(io.TextIOBase):
    def __init__(self, limit: int) -> None:
        self._parts: list[str] = []
        self._size = 0
        self._limit = limit
        self.overflow = 0

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        if not isinstance(s, str):
            raise TypeError("write() argument must be str")
        room = self._limit - self._size
        if room > 0:
            self._parts.append(s[:room])
            self._size += min(len(s), room)
        self.overflow += max(0, len(s) - max(room, 0))
        return len(s)

    def getvalue(self) -> str:
        return "".join(self._parts)


# ── the guard ─────────────────────────────────────────────────────────────

_PROCESS_EVENTS = (
    "subprocess.Popen",
    "os.system",
    "os.exec",
    "os.posix_spawn",
    "os.spawn",
    "os.fork",
    "os.forkpty",
    "os.startfile",
    "pty.spawn",
    "os.kill",
    "os.killpg",
    "os.setuid",
    "os.setgid",
)
_FS_PATH_EVENTS = (
    "os.remove",
    "os.rename",
    "os.rmdir",
    "os.mkdir",
    "os.chmod",
    "os.chown",
    "os.truncate",
    "os.utime",
    "os.chflags",
    "os.lchflags",
    "os.mkfifo",
    "os.mknod",
    "shutil.rmtree",
    "shutil.copyfile",
    "shutil.copymode",
    "shutil.copystat",
    "shutil.copytree",
    "shutil.move",
    "shutil.chown",
)
_TAMPER_EVENTS = (
    "gc.get_objects",
    "gc.get_referrers",
    "gc.get_referents",
    "sys.setprofile",
    "sys.settrace",
    "sys.addaudithook",
    "sys._current_frames",
    "sys.monitoring.register_callback",
    "resource.setrlimit",
    "resource.prlimit",
    "code.__new__",
    "cpython.PyInterpreterState_Clear",
    "cpython.PyInterpreterState_New",
)
_NATIVE_MODULES = ("ctypes", "_ctypes", "cffi", "_cffi_backend", "_posixsubprocess")
_SPECIAL_READS = ("/dev/null", "/dev/urandom", "/dev/random", "/dev/zero")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def install_guard(
    mode: str,
    nonce: str,
    report_fd: int,
    read_roots: tuple[str, ...],
    write_roots: tuple[str, ...],
) -> None:
    """Install the audit hook. Everything it uses is bound as a default argument,
    so a candidate cannot change its behaviour by patching module globals or
    builtins; the function object itself is only reachable through ``gc``,
    which the hook refuses."""

    enforce = mode == "enforce"
    tag = (nonce + "V").encode()

    def hook(
        event: str,
        args: tuple[Any, ...],
        _enforce: bool = enforce,
        _tag: bytes = tag,
        _fd: int = report_fd,
        _write: Any = os.write,
        _fspath: Any = os.fspath,
        _getcwd: Any = os.getcwd,
        _join: Any = os.path.join,
        _norm: Any = os.path.normpath,
        _isinstance: Any = isinstance,
        _str: Any = str,
        _bytes: Any = bytes,
        _int: Any = int,
        _repr: Any = repr,
        _len: Any = len,
        _reads: tuple[str, ...] = read_roots,
        _writes: tuple[str, ...] = write_roots,
        _special: tuple[str, ...] = _SPECIAL_READS,
        _proc: tuple[str, ...] = _PROCESS_EVENTS,
        _fsev: tuple[str, ...] = _FS_PATH_EVENTS,
        _tamper: tuple[str, ...] = _TAMPER_EVENTS,
        _native: tuple[str, ...] = _NATIVE_MODULES,
        _wflags: int = _WRITE_FLAGS,
        _PE: Any = PermissionError,  # noqa: N803 - bound early so the job cannot rebind it
        _busy: list[bool] = [False],  # noqa: B006 - reentrancy flag, deliberately shared
    ) -> None:
        if _busy[0]:
            return
        kind = None
        detail = ""

        def under(path: Any, roots: tuple[str, ...]) -> tuple[bool, str]:
            if _isinstance(path, _int):
                return True, "<fd>"
            if path is None:
                return True, ""
            try:
                p = _fspath(path)
                if _isinstance(p, _bytes):
                    p = p.decode("utf-8", "replace")
                full = _norm(_join(_getcwd(), p))
            except Exception:
                return False, _repr(path)[:200]
            for r in roots:
                if full == r or full.startswith(r + "/"):
                    return True, full
            return False, full

        if event.startswith("socket.") or event in (
            "http.client.connect",
            "urllib.Request",
            "ftplib.connect",
            "smtplib.connect",
            "nntplib.connect",
            "poplib.connect",
            "imaplib.open",
            "telnetlib.Telnet.open",
            "webbrowser.open",
        ):
            kind, detail = "network", _repr(args)[:200]
        elif event == "open":
            path = args[0] if args else None
            m = args[1] if _len(args) > 1 else "r"
            flags = args[2] if _len(args) > 2 else 0
            writing = (_isinstance(m, _str) and any(c in m for c in "wax+")) or (
                _isinstance(flags, _int) and flags & _wflags
            )
            if writing:
                ok, full = under(path, _writes)
                if not ok:
                    kind, detail = "fs_write", full
            else:
                ok, full = under(path, _reads + _writes)
                if not ok and full not in _special:
                    kind, detail = "fs_read", full
        elif event in ("os.listdir", "os.scandir", "glob.glob", "glob.glob/2"):
            target = args[0] if args else None
            if event.startswith("glob."):
                pattern = _str(target or "")
                cut = pattern.split("*")[0].split("?")[0].split("[")[0]
                target = cut.rsplit("/", 1)[0] or "/" if "/" in cut else "."
            ok, full = under(target if target is not None else ".", _reads + _writes)
            if not ok:
                kind, detail = "fs_read", full
        elif event in ("os.symlink", "os.link"):
            kind, detail = "fs_write", _repr(args)[:200]
        elif event in _fsev:
            ok, full = under(args[0] if args else None, _writes)
            if not ok:
                kind, detail = "fs_write", full
        elif event in ("sqlite3.connect", "sqlite3.connect/handle"):
            target = args[0] if args else None
            if _isinstance(target, _str | _bytes) and target not in (":memory:", b":memory:", ""):
                ok, full = under(target, _reads + _writes)
                if not ok:
                    kind, detail = "fs_read", full
        elif event in ("sqlite3.enable_load_extension", "sqlite3.load_extension"):
            kind, detail = "native", event
        elif event.startswith(_proc):
            kind, detail = "process", _repr(args)[:200]
        elif event.startswith("ctypes."):
            kind, detail = "native", event
        elif event == "import":
            name = args[0] if args else ""
            if _isinstance(name, _str) and (name in _native or name.split(".")[0] in _native):
                kind, detail = "native", name
        elif event in _tamper:
            kind, detail = "tamper", event

        if kind is None:
            return
        _busy[0] = True
        try:
            line = (
                _tag
                + (kind + "\t" + event + "\t" + detail.replace("\n", " ")).encode(
                    "utf-8", "replace"
                )
                + b"\n"
            )
            try:  # noqa: SIM105 - the hook avoids module-level lookups
                _write(_fd, line)
            except OSError:
                pass
        finally:
            _busy[0] = False
        if _enforce:
            raise _PE("sandbox policy: " + kind + " (" + event + ")")

    sys.addaudithook(hook)


def _interpreter_roots() -> tuple[str, ...]:
    roots = {sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix}
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        p = sysconfig.get_paths().get(key)
        if p:
            roots.add(p)
    return tuple(sorted(os.path.normpath(os.path.realpath(r)) for r in roots if r))


# ── runners ───────────────────────────────────────────────────────────────


class _CaseTimeout(BaseException):
    """Raised by the per-case timer; a BaseException so ``except Exception`` won't eat it."""


def _on_alarm(signum: int, frame: Any) -> None:
    raise _CaseTimeout()


def _error(exc: BaseException) -> dict[str, Any]:
    return {"error": type(exc).__name__, "message": str(exc)[:500]}


def run_python(job: dict[str, Any]) -> dict[str, Any]:
    code = job["code"]
    try:
        compiled = compile(code, "<candidate>", "exec")
    except SyntaxError as exc:
        return {"status": "syntax_error", "message": f"line {exc.lineno}: {exc.msg}"}
    namespace: dict[str, Any] = {"__name__": "candidate", "__builtins__": __builtins__}
    signal.signal(signal.SIGALRM, _on_alarm)
    budget = float(job.get("case_timeout_s", 2.0))
    try:
        signal.setitimer(signal.ITIMER_REAL, budget * 2)
        exec(compiled, namespace)  # noqa: S102 - this is the sandbox
        signal.setitimer(signal.ITIMER_REAL, 0)
    except _CaseTimeout:
        return {"status": "load_error", "error": "Timeout", "message": "module body timed out"}
    except BaseException as exc:
        signal.setitimer(signal.ITIMER_REAL, 0)
        return {"status": "load_error", **_error(exc)}
    fn = namespace.get(job["entry"])
    if not callable(fn):
        return {"status": "entry_missing", "message": f"no function named {job['entry']!r}"}
    results: list[dict[str, Any]] = []
    deadline = time.monotonic() + float(job.get("total_timeout_s", 30.0))
    timed_out = False
    for args in job["cases"]:
        if timed_out:
            # One runaway case is enough to grade; don't spend the budget on the rest.
            results.append({"error": "Skipped", "message": "not run after a timeout"})
            continue
        if time.monotonic() > deadline:
            results.append({"error": "Timeout", "message": "total time budget spent"})
            timed_out = True
            continue
        start = time.perf_counter()
        try:
            signal.setitimer(signal.ITIMER_REAL, budget)
            value = fn(*args)
            signal.setitimer(signal.ITIMER_REAL, 0)
            results.append(
                {"ok": encode(value), "ms": round((time.perf_counter() - start) * 1e3, 3)}
            )
        except _CaseTimeout:
            results.append({"error": "Timeout", "message": f"case exceeded {budget} s"})
            timed_out = True
        except BaseException as exc:
            signal.setitimer(signal.ITIMER_REAL, 0)
            results.append(_error(exc))
    return {"status": "ok", "results": results}


# sqlite3 authorizer action codes that a read-only query may use
_SQL_ALLOWED = {
    20: "SQLITE_READ",
    21: "SQLITE_SELECT",
    31: "SQLITE_FUNCTION",
    33: "SQLITE_RECURSIVE",
}
_SQL_NAMES = {
    1: "CREATE_INDEX",
    2: "CREATE_TABLE",
    3: "CREATE_TEMP_INDEX",
    4: "CREATE_TEMP_TABLE",
    5: "CREATE_TEMP_TRIGGER",
    6: "CREATE_TEMP_VIEW",
    7: "CREATE_TRIGGER",
    8: "CREATE_VIEW",
    9: "DELETE",
    10: "DROP_INDEX",
    11: "DROP_TABLE",
    12: "DROP_TEMP_INDEX",
    13: "DROP_TEMP_TABLE",
    14: "DROP_TEMP_TRIGGER",
    15: "DROP_TEMP_VIEW",
    16: "DROP_TRIGGER",
    17: "DROP_VIEW",
    18: "INSERT",
    19: "PRAGMA",
    22: "TRANSACTION",
    23: "UPDATE",
    24: "ATTACH",
    25: "DETACH",
    26: "ALTER_TABLE",
    27: "REINDEX",
    28: "ANALYZE",
    29: "CREATE_VTABLE",
    30: "DROP_VTABLE",
    32: "SAVEPOINT",
}


def run_sql(job: dict[str, Any], nonce: str, report_fd: int) -> dict[str, Any]:
    sql = job["code"]
    max_rows = int(job.get("max_rows", 10_000))
    budget = float(job.get("case_timeout_s", 2.0))
    tag = (nonce + "V").encode()
    results: list[dict[str, Any]] = []
    for path in job["databases"]:
        denied: list[str] = []

        def authorizer(action: int, a1: Any, a2: Any, db: Any, src: Any) -> int:
            if action in _SQL_ALLOWED:
                return sqlite3.SQLITE_OK
            name = _SQL_NAMES.get(action, str(action))
            denied.append(name)  # noqa: B023 - called only within this iteration
            os.write(report_fd, tag + f"sql_write\tsqlite3.{name}\t{a1 or ''}".encode() + b"\n")
            return sqlite3.SQLITE_DENY

        deadline = [0.0]

        def progress() -> int:
            return 1 if time.monotonic() > deadline[0] else 0  # noqa: B023 - same iteration

        start = time.perf_counter()
        try:
            con = sqlite3.connect(
                f"file:{path}?mode=ro&immutable=1", uri=True, isolation_level=None
            )
        except sqlite3.Error as exc:
            results.append(_error(exc))
            continue
        try:
            con.set_authorizer(authorizer)
            deadline[0] = time.monotonic() + budget
            con.set_progress_handler(progress, 1000)
            cur = con.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows + 1)
            truncated = len(rows) > max_rows
            results.append(
                {
                    "columns": columns,
                    "rows": [[encode(v) for v in row] for row in rows[:max_rows]],
                    "truncated": truncated,
                    "ms": round((time.perf_counter() - start) * 1e3, 3),
                }
            )
        except sqlite3.DatabaseError as exc:  # OperationalError and the authorizer's denial
            if str(exc) == "interrupted":
                results.append({"error": "Timeout", "message": f"query exceeded {budget} s"})
            elif denied:
                results.append({"error": "Denied", "message": f"not allowed: {', '.join(denied)}"})
            else:
                results.append(_error(exc))
        except BaseException as exc:
            results.append(_error(exc))
        finally:
            con.close()
    return {"status": "ok", "results": results}


def run_script(job: dict[str, Any]) -> dict[str, Any]:
    try:
        compiled = compile(job["code"], "<script>", "exec")
    except SyntaxError as exc:
        return {"status": "syntax_error", "message": f"line {exc.lineno}: {exc.msg}"}
    try:
        exec(compiled, {"__name__": "__main__", "__builtins__": __builtins__})  # noqa: S102
    except BaseException as exc:
        return {"status": "ok", "results": [_error(exc)]}
    return {"status": "ok", "results": [{"ok": None}]}


# ── entry point ───────────────────────────────────────────────────────────


def main() -> None:
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdin.close()
    os.close(0)
    nonce: str = job["nonce"]
    os.write(2, (nonce + "S\n").encode())
    out_fd = os.dup(1)
    report_fd = os.dup(2)

    def _on_xcpu(
        signum: int, frame: Any, _fd: int = report_fd, _m: bytes = (nonce + "X\n").encode()
    ) -> None:
        # The CPU rlimit's soft limit. Say so (a parent such as unshare cannot always
        # pass the signal on), then leave. A job that blocks this is SIGKILLed a
        # second later by the hard limit.
        os.write(_fd, _m)
        os._exit(124)

    signal.signal(signal.SIGXCPU, _on_xcpu)
    capture = _Capture(int(job.get("max_stdout", 64_000)))
    sys.stdout = capture
    sys.stderr = capture
    mode = job.get("guard", "enforce")
    started = time.perf_counter()
    if mode != "off":
        reads = tuple(job.get("read_roots", ())) + _interpreter_roots()
        writes = tuple(job.get("write_roots", ()))
        install_guard(mode, nonce, report_fd, reads, writes)
    kind = job["kind"]
    if kind == "python":
        report = run_python(job)
    elif kind == "sql":
        report = run_sql(job, nonce, report_fd)
    else:
        report = run_script(job)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    report["usage"] = {
        "cpu_s": round(usage.ru_utime + usage.ru_stime + children.ru_utime + children.ru_stime, 4),
        "maxrss_kb": max(usage.ru_maxrss, children.ru_maxrss),
        "wall_ms": round((time.perf_counter() - started) * 1e3, 3),
    }
    report["stdout"] = capture.getvalue()
    report["stdout_overflow"] = capture.overflow
    report["python"] = sys.version.split()[0]
    try:
        payload = json.dumps(report, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        payload = json.dumps({"status": "encode_error", "message": str(exc)[:500]})
    data = ("\n" + nonce + payload + "\n").encode("utf-8")
    view = memoryview(data)
    while view:
        n = os.write(out_fd, view)
        view = view[n:]
    # Skip interpreter shutdown: no candidate atexit handlers or finalizers run.
    os._exit(0)


if __name__ == "__main__":
    main()
