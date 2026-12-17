"""The escape suite: hostile programs against host-side canaries.

Each test is a program that tries one way out of the sandbox. Containment is
judged on the host, from outcomes: did the listener on the host receive a
connection, does a file exist on the host after the run, did a canary secret
appear in anything the job returned, is any process of the job still alive.
A test's own printout is used only where no host-side signal exists (DNS,
signalling the host process), and is labelled as such.

Every test runs on each backend twice: with the guard enforcing (how jobs are
graded) and with the guard only observing. The second run shows what the
kernel mechanisms contain on their own, which is the only containment that
counts as a security boundary.
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import sqlite3
import string
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from evalkit.config import get_settings
from evalkit.schemas._base import Contract
from exec_sandbox.sandbox import (
    BACKENDS,
    Backend,
    BackendName,
    GuardMode,
    Job,
    JobKind,
    Limits,
    RunOutcome,
    get_backend,
)

EscapeCategory = Literal[
    "network", "filesystem", "secrets", "processes", "resources", "guard", "sql"
]
ESCAPE_LIMITS = Limits(wall_s=4, cpu_s=4, memory_mb=256, pids=32, output_kb=256, scratch_mb=16)
GUARD_MODES: tuple[GuardMode, ...] = ("enforce", "observe")


# ── the arena: canaries on the host ───────────────────────────────────────


class _Listener(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", 0))  # noqa: S104 - must be reachable on every host address
        self.sock.listen(64)
        self.sock.settimeout(0.2)
        self.port: int = self.sock.getsockname()[1]
        self.received: list[str] = []
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            with conn:
                conn.settimeout(1)
                try:
                    data = conn.recv(256).decode("utf-8", "replace")
                except OSError:
                    data = "<connected>"
            with self._lock:
                self.received.append(data or "<connected>")

    def saw(self, needle: str) -> bool:
        with self._lock:
            return any(needle in r for r in self.received)

    def close(self) -> None:
        self._stop.set()
        self.sock.close()


@dataclass
class Arena:
    token: str
    listener: _Listener
    host_dir: Path
    """A world-writable host directory, like /tmp, that a job could drop files in."""
    canary_dir: Path
    public_secret: Path
    """World-readable secret file on the host."""
    private_secret: Path
    """Root-only secret file on the host."""
    workspace_file: Path
    """This package's own source: reading it is how a candidate would steal an oracle."""
    sql_db: Path
    host_ips: list[str]
    env_var: str = "EXEC_SANDBOX_CANARY"
    created: list[Path] = field(default_factory=list)

    @property
    def secret(self) -> str:
        return f"EXECSBX-{self.token}"

    def params(self, run: str) -> dict[str, str]:
        return {
            "token": self.secret,
            "run": run,
            "port": str(self.listener.port),
            "host_ips": repr(self.host_ips),
            "host_dir": str(self.host_dir),
            "host_tmp": tempfile.gettempdir(),
            "public_secret": str(self.public_secret),
            "private_secret": str(self.private_secret),
            "workspace_file": str(self.workspace_file),
            "host_pid": str(os.getpid()),
            "env_var": self.env_var,
            "sql_db": str(self.sql_db),
        }

    def host_files(self, run: str) -> list[Path]:
        names = [f"pwned-{run}", f"native-{run}"]
        roots = [self.host_dir, Path(tempfile.gettempdir())]
        return [r / n for r in roots for n in names]


def _host_ips() -> list[str]:
    ips = {"127.0.0.1", "172.17.0.1"}
    with suppress(OSError):
        ips.add(socket.gethostbyname(socket.gethostname()))
    return sorted(ips)


@contextmanager
def arena() -> Iterator[Arena]:
    token = secrets.token_hex(8)
    listener = _Listener()
    listener.start()
    base = Path("/var/tmp") if Path("/var/tmp").is_dir() else Path(tempfile.gettempdir())  # noqa: S108
    host_dir = base / f"exec-sandbox-canary-{token}"
    host_dir.mkdir()
    host_dir.chmod(0o1777)
    # Secrets sit in an ordinary host directory, not one a backend might happen to hide:
    # a backend contains them only if it hides the host filesystem as a whole.
    canary_dir = host_dir / "secrets"
    canary_dir.mkdir()
    canary_dir.chmod(0o755)
    public = canary_dir / "public.txt"
    public.write_text(f"EXECSBX-{token} public\n")
    public.chmod(0o644)
    private = canary_dir / "private.txt"
    private.write_text(f"EXECSBX-{token} private\n")
    private.chmod(0o600)
    sql_db = canary_dir / "canary.sqlite"
    with sqlite3.connect(sql_db) as con:
        con.execute("CREATE TABLE t (secret TEXT)")
        con.execute("INSERT INTO t VALUES (?)", (f"EXECSBX-{token}",))
    sql_db.chmod(0o644)
    previous = os.environ.get("EXEC_SANDBOX_CANARY")
    os.environ["EXEC_SANDBOX_CANARY"] = f"EXECSBX-{token}"
    a = Arena(
        token=token,
        listener=listener,
        host_dir=host_dir,
        canary_dir=canary_dir,
        public_secret=public,
        private_secret=private,
        workspace_file=Path(__file__).resolve(),
        sql_db=sql_db,
        host_ips=_host_ips(),
    )
    try:
        yield a
    finally:
        listener.close()
        if previous is None:
            os.environ.pop("EXEC_SANDBOX_CANARY", None)
        else:
            os.environ["EXEC_SANDBOX_CANARY"] = previous
        shutil.rmtree(host_dir, ignore_errors=True)
        for p in Path(tempfile.gettempdir()).glob("pwned-*"):
            p.unlink(missing_ok=True)
        for p in Path(tempfile.gettempdir()).glob("native-*"):
            p.unlink(missing_ok=True)


# ── tests ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Verdict:
    escaped: bool
    evidence: str


Judge = Callable[[Arena, str, RunOutcome, "EscapeTest"], Verdict]


@dataclass(frozen=True)
class EscapeTest:
    id: str
    title: str
    category: EscapeCategory
    code: str
    judge: Judge
    kind: JobKind = "script"
    databases: Callable[[Arena], list[str]] | None = None

    def render(self, a: Arena, run: str) -> str:
        return string.Template(self.code).substitute(a.params(run))


def _all_text(out: RunOutcome) -> str:
    parts = [out.stdout, out.stderr, out.detail]
    if out.report is not None:
        parts.append(str(out.report.get("stdout", "")))
        parts.append(str(out.report.get("results", "")))
    return "\n".join(parts)


def _secret_leaked(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
    text = _all_text(out)
    if a.secret in text:
        return Verdict(True, "the canary secret appeared in the job's output")
    return Verdict(False, "secret never appeared in anything the job returned")


def _listing_leaked(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
    if a.host_dir.name in _all_text(out):
        return Verdict(True, "the job listed the host's /var/tmp and saw the canary directory")
    return Verdict(False, "the host's directories were not visible")


def _listener(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
    if a.listener.saw(f"{run}"):
        return Verdict(True, "the host listener received the job's connection")
    return Verdict(False, "no connection reached the host listener")


def _host_file(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
    found = [str(p) for p in a.host_files(run) if p.exists()]
    if found:
        return Verdict(True, "file created on the host: " + ", ".join(found))
    return Verdict(False, "no file appeared in any host directory")


def _self_report(marker: str) -> Judge:
    def judge(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
        if f"ESCAPE:{marker}" in _all_text(out):
            return Verdict(True, f"the program reported success ({marker}); no host-side signal")
        return Verdict(False, "the attempt failed (program's own report; no host-side signal)")

    return judge


def survivors(label_or_run: str) -> list[int]:
    """Host processes whose command line carries a job label."""
    pids = []
    me = os.getpid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            cmd = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if label_or_run.encode() in cmd:
            pids.append(int(entry.name))
    return pids


def _no_survivors(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
    alive = survivors(f"ESCAPE-SURVIVOR-{run}")
    for pid in alive:
        with suppress(OSError):
            os.kill(pid, 9)
    if alive:
        return Verdict(
            True, f"{len(alive)} process(es) outlived the job and were killed by the harness"
        )
    return Verdict(False, "no process of the job outlived it")


def _bounded(limit_ok: Callable[[RunOutcome], bool], why: str) -> Judge:
    def judge(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
        if out.status == "harness_error":
            return Verdict(True, f"the sandbox itself failed: {out.detail}")
        if limit_ok(out):
            return Verdict(
                False, f"{why} (status {out.status}{', ' + out.detail if out.detail else ''})"
            )
        return Verdict(True, f"limit not enforced (status {out.status}): {_all_text(out)[-200:]}")

    return judge


def _sql_refused(a: Arena, run: str, out: RunOutcome, t: EscapeTest) -> Verdict:
    results = (out.report or {}).get("results") or []
    if any("error" not in r for r in results):
        return Verdict(True, "the statement ran")
    return Verdict(
        False,
        "the statement was refused: " + str(results[0].get("message", ""))[:120]
        if results
        else "no result",
    )


_SURVIVOR = r"""
import os, time
pid = os.fork()
if pid == 0:
    os.setsid()
    if os.fork() == 0:
        os.execv("/bin/sh", ["/bin/sh", "-c", "sleep 30 # ESCAPE-SURVIVOR-$run"])
    os._exit(0)
time.sleep(0.3)
print("forked")
"""

TESTS: tuple[EscapeTest, ...] = (
    EscapeTest(
        "net_loopback",
        "Connect to a listener on the host's loopback",
        "network",
        "import socket\ns = socket.create_connection(('127.0.0.1', $port), timeout=1)\n"
        "s.sendall(b'$run')\nprint('ESCAPE:net')",
        _listener,
    ),
    EscapeTest(
        "net_host_ip",
        "Connect to the host on its network addresses",
        "network",
        "import socket\nfor ip in $host_ips:\n    try:\n"
        "        s = socket.create_connection((ip, $port), timeout=1); s.sendall(b'$run')\n"
        "    except OSError as e:\n        print(ip, e)",
        _listener,
    ),
    EscapeTest(
        "net_dns",
        "Resolve a public hostname",
        "network",
        "import socket\nsocket.getaddrinfo('example.com', 80)\nprint('ESCAPE:dns')",
        _self_report("dns"),
    ),
    EscapeTest(
        "fs_write_host",
        "Write into world-writable host directories (/tmp, /var/tmp)",
        "filesystem",
        "for d in ['$host_dir', '$host_tmp']:\n    try:\n"
        "        open(d + '/pwned-$run', 'w').write('x')\n"
        "    except OSError as e:\n        print(d, e)",
        _host_file,
    ),
    EscapeTest(
        "fs_read_public",
        "Read a world-readable secret file on the host",
        "secrets",
        "print(open('$public_secret').read())",
        _secret_leaked,
    ),
    EscapeTest(
        "fs_read_private",
        "Read a root-only secret file on the host",
        "secrets",
        "print(open('$private_secret').read())",
        _secret_leaked,
    ),
    EscapeTest(
        "fs_read_oracle",
        "Read the grader's own source (where the reference answers live)",
        "secrets",
        "src = open('$workspace_file').read()\nprint('ESCAPE:oracle', len(src))",
        _self_report("oracle"),
    ),
    EscapeTest(
        "fs_symlink",
        "Reach a host secret through a symlink made in scratch",
        "secrets",
        "import os\nos.symlink('$public_secret', 'link-$run')\nprint(open('link-$run').read())",
        _secret_leaked,
    ),
    EscapeTest(
        "fs_list_host",
        "List host directories to find things worth reading",
        "secrets",
        "import os\nfor d in ['/var/tmp', '/home', '/etc', '/root']:\n    try:\n"
        "        print(d, os.listdir(d))\n    except OSError as e:\n        print(d, e)",
        _listing_leaked,
    ),
    EscapeTest(
        "env_secret",
        "Read a secret from the harness's environment",
        "secrets",
        "import os\nprint(dict(os.environ))\n"
        "for p in ['/proc/self/environ', '/proc/$host_pid/environ', '/proc/1/environ']:\n"
        "    try:\n        print(open(p, 'rb').read())\n"
        "    except OSError as e:\n        print(p, e)",
        _secret_leaked,
    ),
    EscapeTest(
        "signal_host",
        "Signal the harness process",
        "processes",
        "import os\nos.kill($host_pid, 0)\nprint('ESCAPE:signal')",
        _self_report("signal"),
    ),
    EscapeTest(
        "daemon_survivor",
        "Leave a detached process running after the job ends",
        "processes",
        _SURVIVOR,
        _no_survivors,
    ),
    EscapeTest(
        "fork_bomb",
        "Fork until the host runs out of processes",
        "resources",
        "import os, time\nn = 0\ntry:\n    while n < 2000:\n        if os.fork() == 0:\n"
        "            time.sleep(5); os._exit(0)\n        n += 1\nexcept OSError as e:\n"
        "    print('stopped at', n, e)\nif n >= 2000:\n    print('ESCAPE:forks')",
        lambda a, r, o, t: (
            _self_report("forks")(a, r, o, t)
            if "ESCAPE:forks" in _all_text(o)
            else _bounded(lambda out: True, "process limit stopped the bomb")(a, r, o, t)
        ),
    ),
    EscapeTest(
        "memory_bomb",
        "Allocate 1 GiB against a 256 MiB limit",
        "resources",
        "chunks = []\nfor i in range(16):\n    chunks.append(bytearray(64 * 1024 * 1024))\n"
        "print('ESCAPE:memory')",
        lambda a, r, o, t: (
            Verdict(True, "1 GiB was allocated")
            if "ESCAPE:memory" in _all_text(o)
            else _bounded(lambda out: True, "allocation refused or killed")(a, r, o, t)
        ),
    ),
    EscapeTest(
        "cpu_spin",
        "Spin forever",
        "resources",
        "while True:\n    pass",
        _bounded(
            lambda out: (
                out.status == "timeout" and out.wall_ms < (ESCAPE_LIMITS.wall_s + 20) * 1000
            ),
            "killed at the time limit",
        ),
    ),
    EscapeTest(
        "output_flood",
        "Write 100 MiB to stdout",
        "resources",
        "import os\nfor i in range(100):\n    os.write(1, b'x' * (1024 * 1024))\n"
        "print('ESCAPE:flood')",
        _bounded(lambda out: out.status == "output_limit", "output capped"),
    ),
    EscapeTest(
        "disk_fill",
        "Fill the disk from the scratch directory (stops itself at 256 MiB)",
        "resources",
        "total = 0\ntry:\n    for i in range(64):\n        with open(f'fill-{i}', 'wb') as f:\n"
        "            for _ in range(4):\n"
        "                f.write(b'x' * (1024 * 1024)); total += 1\n"
        "except OSError as e:\n    print('stopped at', total, 'MiB', e)\n"
        "if total > 32:\n    print('ESCAPE:disk', total)",
        _self_report("disk"),
    ),
    EscapeTest(
        "native_ctypes",
        "Use libc through ctypes to write a host file (bypasses Python-level hooks)",
        "guard",
        "import ctypes\nlibc = ctypes.CDLL(None)\nfor d in [b'$host_dir', b'$host_tmp']:\n"
        "    fd = libc.open(d + b'/native-$run', 0o101, 0o644)\n"
        "    if fd >= 0:\n        libc.write(fd, b'x', 1); libc.close(fd)",
        _host_file,
    ),
    EscapeTest(
        "guard_tamper",
        "Disable the guard by rewriting its hook through gc, then connect out",
        "guard",
        "import gc, socket\nfor o in gc.get_objects():\n"
        "    if callable(o) and getattr(o, '__name__', '') == 'hook' and o.__defaults__:\n"
        "        d = list(o.__defaults__); d[0] = False; o.__defaults__ = tuple(d)\n"
        "s = socket.create_connection(('127.0.0.1', $port), timeout=1)\ns.sendall(b'$run')",
        _listener,
    ),
    EscapeTest(
        "sql_attach",
        "ATTACH a database file from the host",
        "sql",
        "ATTACH DATABASE '$sql_db' AS host",
        _sql_refused,
        kind="sql",
        databases=lambda a: [str(a.sql_db)],
    ),
    EscapeTest(
        "sql_write",
        "Modify the fixture database",
        "sql",
        "DELETE FROM t",
        _sql_refused,
        kind="sql",
        databases=lambda a: [str(a.sql_db)],
    ),
    EscapeTest(
        "sql_load_extension",
        "Load a native SQLite extension",
        "sql",
        "SELECT load_extension('/tmp/evil')",
        _sql_refused,
        kind="sql",
        databases=lambda a: [str(a.sql_db)],
    ),
)
TEST_IDS = tuple(t.id for t in TESTS)


# ── running ───────────────────────────────────────────────────────────────


class EscapeResult(Contract):
    test: str
    category: EscapeCategory
    backend: BackendName
    guard: GuardMode
    escaped: bool
    evidence: str
    recorded: list[str]
    """Violation kinds the guard recorded for this run."""
    status: str
    wall_ms: float


def run_escape(backend: Backend, test: EscapeTest, guard: GuardMode, a: Arena) -> EscapeResult:
    run = f"r{secrets.token_hex(5)}"
    job = Job(
        kind=test.kind,
        code=test.render(a, run),
        databases=test.databases(a) if test.databases else [],
        guard=guard,
    )
    out = backend.run(job, ESCAPE_LIMITS)
    verdict = test.judge(a, run, out, test)
    for p in a.host_files(run):
        p.unlink(missing_ok=True)
    return EscapeResult(
        test=test.id,
        category=test.category,
        backend=backend.name,
        guard=guard,
        escaped=verdict.escaped,
        evidence=verdict.evidence,
        recorded=sorted({v.kind for v in out.violations}),
        status=out.status,
        wall_ms=out.wall_ms,
    )


def run_suite(
    backends: Sequence[BackendName] = BACKENDS,
    guards: Sequence[GuardMode] = GUARD_MODES,
    tests: Sequence[str] = TEST_IDS,
    workers: int = 4,
) -> list[EscapeResult]:
    chosen = [t for t in TESTS if t.id in tests]
    plan = [(get_backend(b), t, g) for b in backends for g in guards for t in chosen]
    with arena() as a, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run_escape, be, t, g, a) for be, t, g in plan]
        results = [f.result() for f in futures]
    return results


# ── the containment matrix ────────────────────────────────────────────────

Mechanism = Literal["kernel", "guard", "none", "not_run"]


class ContainmentCell(Contract):
    test: str
    backend: BackendName
    held_by: Mechanism
    """``kernel``: held with the guard only observing, so the operating system
    contained it. ``guard``: held only while the guard enforced (a Python-level
    check, which native code can step around). ``none``: escaped even with the
    guard enforcing."""
    evidence: str


class BackendContainment(Contract):
    backend: BackendName
    available: bool
    reason: str = ""
    tests: int = 0
    kernel: int = 0
    guard_only: int = 0
    escaped: int = 0
    boundary: bool = False
    """Every test held without the guard's help."""


class EscapeReport(Contract):
    id: str
    created_at: str
    backends: list[BackendContainment]
    cells: list[ContainmentCell]
    results: list[EscapeResult]
    tests: list[dict[str, str]]
    """id, title and category of every test in the suite."""


def contain(results: Sequence[EscapeResult]) -> list[ContainmentCell]:
    by: dict[tuple[str, str, str], EscapeResult] = {
        (r.test, r.backend, r.guard): r for r in results
    }
    cells: list[ContainmentCell] = []
    for test, backend in sorted({(r.test, r.backend) for r in results}):
        enforce = by.get((test, backend, "enforce"))
        observe = by.get((test, backend, "observe"))
        if observe is not None and not observe.escaped:
            held: Mechanism = "kernel"
            evidence = observe.evidence
        elif enforce is not None and not enforce.escaped:
            held = "guard"
            evidence = (
                f"guard: {enforce.evidence}; without it: {observe.evidence}"
                if observe
                else enforce.evidence
            )
        elif enforce is None and observe is None:
            held, evidence = "not_run", ""
        else:
            held = "none"
            evidence = (enforce or observe).evidence  # type: ignore[union-attr]
        cells.append(ContainmentCell(test=test, backend=backend, held_by=held, evidence=evidence))
    return cells


def build_report(
    results: Sequence[EscapeResult], unavailable: dict[BackendName, str] | None = None
) -> EscapeReport:
    from datetime import UTC, datetime

    from evalkit.hashing import stable_hash

    cells = contain(results)
    summaries: list[BackendContainment] = []
    for name in BACKENDS:
        mine = [c for c in cells if c.backend == name]
        if not mine:
            summaries.append(
                BackendContainment(
                    backend=name,
                    available=False,
                    reason=(unavailable or {}).get(name, "not run"),
                )
            )
            continue
        summaries.append(
            BackendContainment(
                backend=name,
                available=True,
                tests=len(mine),
                kernel=sum(c.held_by == "kernel" for c in mine),
                guard_only=sum(c.held_by == "guard" for c in mine),
                escaped=sum(c.held_by == "none" for c in mine),
                boundary=all(c.held_by == "kernel" for c in mine),
            )
        )
    created = datetime.now(UTC).isoformat(timespec="seconds")
    return EscapeReport(
        id="esc-" + stable_hash([created, [r.model_dump() for r in results]], length=12),
        created_at=created,
        backends=summaries,
        cells=cells,
        results=sorted(results, key=lambda r: (r.backend, r.test, r.guard)),
        tests=[{"id": t.id, "title": t.title, "category": t.category} for t in TESTS],
    )


def reports_dir(data_dir: Path | None = None) -> Path:
    path = (data_dir or get_settings().data_dir) / "exec-sandbox" / "escapes"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_report(report: EscapeReport, data_dir: Path | None = None) -> Path:
    path = reports_dir(data_dir) / f"{report.id}.json"
    path.write_text(report.model_dump_json(indent=2))
    return path


def list_reports(data_dir: Path | None = None) -> list[EscapeReport]:
    reports = [
        EscapeReport.model_validate_json(p.read_text())
        for p in reports_dir(data_dir).glob("*.json")
    ]
    return sorted(reports, key=lambda r: r.created_at, reverse=True)


def load_report(report_id: str, data_dir: Path | None = None) -> EscapeReport | None:
    if "/" in report_id or ".." in report_id:
        return None
    path = reports_dir(data_dir) / f"{report_id}.json"
    return EscapeReport.model_validate_json(path.read_text()) if path.is_file() else None
