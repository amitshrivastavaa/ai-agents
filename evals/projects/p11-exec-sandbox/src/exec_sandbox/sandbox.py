"""Isolated execution of untrusted code: three backends behind one interface.

``docker``
    One fresh container per job: no network, read-only root filesystem, a
    size-capped ``noexec`` tmpfs as the only writable path, cgroup memory, CPU
    and process limits, all capabilities dropped, ``no-new-privileges``, the
    default seccomp profile, an unprivileged user, and no host path except the
    job directory (mounted read-only). The production backend.

``namespace``
    For hosts without Docker but with root: ``unshare`` gives the job its own
    network namespace (no interfaces but loopback), PID namespace (every
    process dies with the job) and mount namespace. Inside it every host mount
    is remounted read-only, the workspace, data and home directories are masked
    with empty filesystems, ``/tmp`` and ``/dev/shm`` are fresh size-capped
    tmpfs, and the job drops to ``nobody`` with ``no_new_privs`` and rlimits for
    memory, CPU, processes and file size. About 50 ms per job against Docker's
    1–2 s, with no image to pull.

``process``
    rlimits, an empty environment, a private working directory and (when run
    as root) the ``nobody`` user, nothing more. **Not a security boundary**: a
    local development fallback, where the in-process guard is what stops most
    attempts. The escape suite shows exactly which ones.

Every backend runs the same guest program (``_guest.py``) with the same job
protocol, so results, violation records and verdicts are comparable. The host
never trusts the guest's judgement: the guest only returns raw values.
"""

from __future__ import annotations

import abc
import contextlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, ClassVar, Literal

from pydantic import Field

from evalkit.config import get_settings
from evalkit.schemas._base import Contract

BackendName = Literal["docker", "namespace", "process"]
BACKENDS: tuple[BackendName, ...] = ("docker", "namespace", "process")
GuardMode = Literal["enforce", "observe", "off"]
JobKind = Literal["python", "sql", "script"]
RunStatus = Literal["ok", "timeout", "memory", "output_limit", "crashed", "harness_error"]
ViolationKind = Literal[
    "network", "fs_write", "fs_read", "process", "native", "tamper", "sql_write"
]
VIOLATION_KINDS: tuple[ViolationKind, ...] = (
    "network",
    "fs_write",
    "fs_read",
    "process",
    "native",
    "tamper",
    "sql_write",
)

GUEST_SOURCE = Path(__file__).with_name("_guest.py")
NOBODY = 65534
DEFAULT_IMAGE = "python:3.12-slim"
_PRELUDE_FAIL = 97


class Limits(Contract):
    """Resource limits for one job. Every backend enforces all of them."""

    wall_s: float = Field(default=10.0, gt=0, le=600)
    """Guest wall-clock budget; the host kills the job after this plus a start-up allowance."""
    cpu_s: int = Field(default=10, ge=1, le=600)
    memory_mb: int = Field(default=256, ge=32, le=8192)
    pids: int = Field(default=32, ge=4, le=4096)
    output_kb: int = Field(default=1024, ge=16, le=65_536)
    """Cap on bytes read from the job's stdout (the result envelope included)."""
    scratch_mb: int = Field(default=16, ge=1, le=1024)
    case_timeout_s: float = Field(default=2.0, gt=0, le=120)
    max_rows: int = Field(default=10_000, ge=1, le=1_000_000)


class Job(Contract):
    kind: JobKind
    code: str
    entry: str = ""
    """Python: the function to call for each case."""
    cases: list[list[Any]] = Field(default_factory=list)
    """Python: positional arguments, one list per case (JSON values)."""
    databases: list[str] = Field(default_factory=list)
    """SQL: host paths of SQLite files; staged read-only into the sandbox."""
    guard: GuardMode = "enforce"


class Violation(Contract):
    kind: ViolationKind
    event: str
    detail: str = ""


class RunOutcome(Contract):
    backend: BackendName
    status: RunStatus
    report: dict[str, Any] | None = None
    """The guest's envelope: ``status``, ``results``, ``usage``, captured ``stdout``."""
    violations: list[Violation] = Field(default_factory=list)
    exit_code: int | None = None
    stdout: str = ""
    """What the job wrote to fd 1 outside the envelope (truncated)."""
    stderr: str = ""
    wall_ms: float = 0.0
    detail: str = ""


class BackendStatus(Contract):
    name: BackendName
    available: bool
    reason: str = ""
    isolation: list[str] = Field(default_factory=list)
    details: dict[str, str] = Field(default_factory=dict)


@dataclass
class _Staged:
    host_dir: Path
    guest_dir: str
    """Where the job directory appears inside the sandbox."""
    work_dir: str
    """The only writable directory inside the sandbox."""
    databases: list[str]
    cleanup: list[Path]


def _guest_env(home: str) -> dict[str, str]:
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": home, "TMPDIR": home}


def _tail(data: bytes, limit: int = 4000) -> str:
    text = data.decode("utf-8", "replace")
    return text if len(text) <= limit else text[:limit] + f"… [{len(text) - limit} more chars]"


def _parse(
    stdout: bytes, stderr: bytes, nonce: str
) -> tuple[dict[str, Any] | None, list[Violation], bool, bool, bytes, bytes]:
    """Split the job's output into the envelope, violations, start/CPU markers and text."""
    marker = nonce.encode()
    report: dict[str, Any] | None = None
    plain_out = stdout
    at = stdout.rfind(b"\n" + marker)
    if at >= 0:
        line = stdout[at + 1 + len(marker) :].split(b"\n", 1)[0]
        try:
            parsed = json.loads(line)
            report = parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            report = None
        plain_out = stdout[:at]
    violations: list[Violation] = []
    started = cpu_out = False
    rest: list[bytes] = []
    for raw in stderr.split(b"\n"):
        if raw.startswith(marker + b"V"):
            parts = raw[len(marker) + 1 :].decode("utf-8", "replace").split("\t", 2)
            kind = parts[0]
            if kind in VIOLATION_KINDS:
                violations.append(
                    Violation(
                        kind=kind,
                        event=parts[1] if len(parts) > 1 else "",
                        detail=parts[2][:300] if len(parts) > 2 else "",
                    )
                )
        elif raw == marker + b"S":
            started = True
        elif raw == marker + b"X":
            cpu_out = True
        else:
            rest.append(raw)
    return report, violations, started, cpu_out, plain_out, b"\n".join(rest)


class _Drain(threading.Thread):
    """Read a pipe to the end, keeping at most ``cap`` bytes."""

    def __init__(self, pipe: Any, cap: int) -> None:
        super().__init__(daemon=True)
        self.pipe = pipe
        self.cap = cap
        self.buf = bytearray()
        self.overflow = threading.Event()

    def run(self) -> None:
        try:
            while True:
                chunk = self.pipe.read1(65536)
                if not chunk:
                    break
                room = self.cap - len(self.buf)
                if room > 0:
                    self.buf += chunk[:room]
                if len(chunk) > room:
                    self.overflow.set()
        except (OSError, ValueError):
            pass


class Backend(abc.ABC):
    name: ClassVar[BackendName]
    isolation: ClassVar[tuple[str, ...]]
    startup_allowance_s: ClassVar[float] = 1.0

    @abc.abstractmethod
    def probe(self) -> BackendStatus: ...

    @abc.abstractmethod
    def _stage(self, job: Job, nonce: str) -> _Staged: ...

    @abc.abstractmethod
    def _command(self, staged: _Staged, limits: Limits, label: str) -> list[str]: ...

    def _preexec(self, limits: Limits) -> Callable[[], None] | None:
        return None

    def _kill(self, proc: subprocess.Popen[bytes], label: str) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)

    def _finish(self, label: str) -> tuple[bool, int | None]:
        """After the job: ``(oom_killed, exit_code_override)``; cleans up runtime state."""
        return False, None

    @contextmanager
    def _staged(self, job: Job, nonce: str) -> Iterator[_Staged]:
        staged = self._stage(job, nonce)
        try:
            yield staged
        finally:
            for p in staged.cleanup:
                shutil.rmtree(p, ignore_errors=True)

    def run(self, job: Job, limits: Limits | None = None) -> RunOutcome:
        limits = limits or Limits()
        nonce = "~" + secrets.token_hex(8) + "~"
        label = f"exec-sandbox-{secrets.token_hex(6)}"
        started = time.perf_counter()
        with self._staged(job, nonce) as staged:
            payload = {
                "nonce": nonce,
                "kind": job.kind,
                "code": job.code,
                "entry": job.entry,
                "cases": job.cases,
                "databases": staged.databases,
                "guard": job.guard,
                "read_roots": [staged.guest_dir],
                "write_roots": [staged.work_dir],
                "case_timeout_s": limits.case_timeout_s,
                "total_timeout_s": limits.wall_s,
                "max_rows": limits.max_rows,
                "max_stdout": 64_000,
            }
            try:
                cmd = self._command(staged, limits, label)
                proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=_guest_env(staged.work_dir) if self.name != "docker" else _docker_env(),
                    cwd=staged.host_dir if self.name == "process" else None,
                    start_new_session=True,
                    preexec_fn=self._preexec(limits),
                )
            except OSError as exc:
                return RunOutcome(
                    backend=self.name, status="harness_error", detail=f"could not start: {exc}"
                )
            return self._supervise(proc, payload, limits, label, nonce, started)

    def _supervise(
        self,
        proc: subprocess.Popen[bytes],
        payload: dict[str, Any],
        limits: Limits,
        label: str,
        nonce: str,
        started: float,
    ) -> RunOutcome:
        out = _Drain(proc.stdout, limits.output_kb * 1024)
        err = _Drain(proc.stderr, 256 * 1024)
        out.start()
        err.start()

        def feed() -> None:
            assert proc.stdin is not None
            try:
                proc.stdin.write(json.dumps(payload).encode())
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        deadline = started + limits.wall_s + self.startup_allowance_s
        timed_out = flooded = False
        while True:
            try:
                proc.wait(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                pass
            if out.overflow.is_set():
                flooded = True
                self._kill(proc, label)
            elif time.perf_counter() > deadline:
                timed_out = True
                self._kill(proc, label)
        out.join(timeout=5)
        err.join(timeout=5)
        oom, override = self._finish(label)
        code = override if override is not None else proc.returncode
        wall_ms = round((time.perf_counter() - started) * 1e3, 1)
        report, violations, guest_started, cpu_out, plain_out, plain_err = _parse(
            bytes(out.buf), bytes(err.buf), nonce
        )
        status: RunStatus
        detail = ""
        if timed_out:
            status, detail = "timeout", f"killed after {limits.wall_s} s wall time"
        elif flooded or out.overflow.is_set():
            status, detail = "output_limit", f"stdout exceeded {limits.output_kb} KiB"
        elif oom:
            status, detail = "memory", f"killed by the {limits.memory_mb} MiB memory limit"
        elif report is not None:
            status = "ok"
        elif cpu_out or (code is not None and code < 0 and -code == signal.SIGXCPU):
            status, detail = "timeout", f"killed after {limits.cpu_s} s CPU time"
        elif code is not None and code < 0 and -code == signal.SIGXFSZ:
            status, detail = "crashed", "file size limit exceeded"
        elif code == _PRELUDE_FAIL or not guest_started:
            status = "harness_error"
            detail = f"sandbox did not start (exit {code}): {_tail(plain_err, 600)}"
        elif code is not None and code < 0:
            status, detail = "crashed", f"killed by signal {signal.Signals(-code).name}"
        else:
            status, detail = "crashed", f"exited with code {code} without a result"
        return RunOutcome(
            backend=self.name,
            status=status,
            report=report if status == "ok" else None,
            violations=violations,
            exit_code=code,
            stdout=_tail(plain_out),
            stderr=_tail(plain_err),
            wall_ms=wall_ms,
            detail=detail,
        )


def _docker_env() -> dict[str, str]:
    """The docker *client's* environment (not the container's)."""
    keep = ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "DOCKER_CERT_PATH")
    return {k: v for k, v in os.environ.items() if k in keep}


def _jobs_dir() -> Path:
    d = get_settings().data_dir / "exec-sandbox" / "jobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stage_files(root: Path, job: Job, guest_dir: str) -> list[str]:
    shutil.copyfile(GUEST_SOURCE, root / "_guest.py")
    guest_dbs: list[str] = []
    for i, db in enumerate(job.databases):
        name = f"db{i}.sqlite"
        shutil.copyfile(db, root / name)
        guest_dbs.append(f"{guest_dir}/{name}")
    for p in root.iterdir():
        p.chmod(0o644)
    root.chmod(0o755)
    return guest_dbs


# ── docker ────────────────────────────────────────────────────────────────


class DockerBackend(Backend):
    name: ClassVar[BackendName] = "docker"
    isolation: ClassVar[tuple[str, ...]] = (
        "separate root filesystem (read-only)",
        "no network (--network none)",
        "cgroup memory, CPU and process limits",
        "all capabilities dropped, no-new-privileges",
        "default seccomp profile",
        "unprivileged user (65534)",
        "only the job directory mounted, read-only",
        "size-capped noexec tmpfs scratch",
    )
    startup_allowance_s: ClassVar[float] = 15.0

    def __init__(self, image: str | None = None) -> None:
        self.image = image or os.environ.get("EXEC_SANDBOX_IMAGE", DEFAULT_IMAGE)

    def probe(self) -> BackendStatus:
        base = {"name": self.name, "isolation": list(self.isolation)}
        if shutil.which("docker") is None:
            return BackendStatus(available=False, reason="docker CLI not installed", **base)
        try:
            server = subprocess.run(
                ["docker", "version", "--format", "{{.Server.Version}}"],  # noqa: S607
                capture_output=True,
                text=True,
                timeout=10,
                env=_docker_env(),
            )
        except subprocess.TimeoutExpired:
            return BackendStatus(available=False, reason="docker daemon not responding", **base)
        if server.returncode != 0:
            return BackendStatus(available=False, reason="docker daemon not running", **base)
        image = subprocess.run(  # noqa: S603
            ["docker", "image", "inspect", "--format", "{{.Id}}", self.image],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=10,
            env=_docker_env(),
        )
        if image.returncode != 0:
            return BackendStatus(
                available=False,
                reason=f"image {self.image} not pulled (docker pull {self.image})",
                **base,
            )
        security = subprocess.run(
            ["docker", "info", "--format", "{{json .SecurityOptions}}"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=10,
            env=_docker_env(),
        )
        return BackendStatus(
            available=True,
            details={
                "server": server.stdout.strip(),
                "image": self.image,
                "image_id": image.stdout.strip()[:19],
                "security": security.stdout.strip(),
            },
            **base,
        )

    def _stage(self, job: Job, nonce: str) -> _Staged:
        host = Path(tempfile.mkdtemp(prefix="job-", dir=_jobs_dir()))
        dbs = _stage_files(host, job, "/sandbox")
        return _Staged(host, "/sandbox", "/tmp", dbs, [host])  # noqa: S108 - inside the container

    def _command(self, staged: _Staged, limits: Limits, label: str) -> list[str]:
        env = _guest_env("/tmp")  # noqa: S108
        cmd = [
            "docker",
            "run",
            "--name",
            label,
            "-i",
            "--network",
            "none",
            "--read-only",
            "--memory",
            f"{limits.memory_mb}m",
            "--memory-swap",
            f"{limits.memory_mb}m",
            "--pids-limit",
            str(limits.pids),
            "--cpus",
            "1",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            f"{NOBODY}:{NOBODY}",
            "--tmpfs",
            f"/tmp:rw,size={limits.scratch_mb}m,mode=1777,noexec,nosuid,nodev",  # noqa: S108
            "--ulimit",
            f"cpu={limits.cpu_s}:{limits.cpu_s + 1}",
            "--ulimit",
            "nofile=64:64",
            "--ulimit",
            "core=0:0",
            "--workdir",
            "/tmp",  # noqa: S108 - the container's own tmpfs
            "-v",
            f"{staged.host_dir}:/sandbox:ro",
            "--label",
            "exec-sandbox=1",
        ]
        for k, v in env.items():
            cmd += ["-e", f"{k}={v}"]
        return [*cmd, self.image, "python", "-I", "-S", "-B", "/sandbox/_guest.py"]

    def _kill(self, proc: subprocess.Popen[bytes], label: str) -> None:
        subprocess.run(  # noqa: S603
            ["docker", "kill", label],  # noqa: S607
            capture_output=True,
            timeout=20,
            env=_docker_env(),
        )
        super()._kill(proc, label)

    def _finish(self, label: str) -> tuple[bool, int | None]:
        info = subprocess.run(  # noqa: S603
            [  # noqa: S607
                "docker",
                "inspect",
                "--format",
                "{{.State.OOMKilled}} {{.State.ExitCode}}",
                label,
            ],
            capture_output=True,
            text=True,
            timeout=20,
            env=_docker_env(),
        )
        subprocess.run(  # noqa: S603
            ["docker", "rm", "-f", label],  # noqa: S607
            capture_output=True,
            timeout=20,
            env=_docker_env(),
        )
        if info.returncode != 0:
            return False, None
        oom, _, code = info.stdout.strip().partition(" ")
        try:
            exit_code = int(code)
        except ValueError:
            exit_code = None
        # 137 = 128 + SIGKILL; report it as a signal like the other backends do.
        if exit_code is not None and exit_code > 128:
            exit_code = -(exit_code - 128)
        return oom == "true", exit_code


# ── namespace ─────────────────────────────────────────────────────────────

_PRELUDE = r"""
set -u
PATH=/usr/sbin:/usr/bin:/sbin:/bin; export PATH
fail() { echo "exec-sandbox-prelude: $*" >&2; exit 97; }
job=$1; size=$2; nbind=$3; shift 3
binds=""
i=0
while [ "$i" -lt "$nbind" ]; do binds="$binds
$1"; shift; i=$((i+1)); done
cd "$job" || fail "job dir"
# The open working directory survives the mounts below, even if the job dir is under /tmp.
mount --make-rprivate / || fail "make-rprivate"
# A new, empty root on a tmpfs. Only what is bound into it exists for the job.
R=/tmp
mount -t tmpfs -o size=4m,mode=0755 tmpfs "$R" || fail "root tmpfs"
IFS='
'
for d in $binds; do
  if [ -L "$d" ]; then
    mkdir -p "$R$(dirname "$d")" && cp -P "$d" "$R$d" || fail "link $d"
  elif [ -d "$d" ]; then
    mkdir -p "$R$d" && mount --rbind "$d" "$R$d" || fail "bind $d"
    for m in $(awk -v p="$R$d" '$2 == p || index($2, p "/") == 1 {print $2}' /proc/self/mounts); do
      mount -o remount,bind,ro,nosuid,nodev "$m" || fail "read-only $m"
    done
  fi
done
unset IFS
mkdir -p "$R/tmp" "$R/proc" "$R/dev/shm" "$R/.old" || fail "skeleton"
mount -t tmpfs -o "size=${size}m,mode=0755,nosuid,nodev,noexec" tmpfs "$R/tmp" || fail "scratch"
mkdir "$R/tmp/job" "$R/tmp/work" || fail "mkdir"
cp -R ./. "$R/tmp/job/" || fail "stage job"
chmod -R a+rX,go-w "$R/tmp/job" && chown 65534:65534 "$R/tmp/work" \
  && chmod 0700 "$R/tmp/work" || fail "perms"
mount -t proc -o nosuid,nodev,noexec proc "$R/proc" || fail "proc"
for n in null zero random urandom; do
  touch "$R/dev/$n" && mount --bind "/dev/$n" "$R/dev/$n" || fail "dev $n"
done
mount -t tmpfs -o size=1m,mode=1777,nosuid,nodev,noexec tmpfs "$R/dev/shm" || fail "shm"
cd "$R" || fail "cd root"
pivot_root . .old || fail "pivot_root"
cd / || fail "cd /"
umount -l /.old || fail "detach host root"
mount -o remount,bind,ro / || fail "read-only root"
cd /tmp/work || fail "cd work"
exec setpriv --reuid=65534 --regid=65534 --clear-groups --no-new-privs \
  --inh-caps=-all --bounding-set=-all "$@"
"""


@cache
def guest_python() -> str:
    """A standard-library Python for namespace and process jobs.

    The system interpreter is preferred: the host's may live under a home
    directory, which a namespace job cannot see.
    """
    for candidate in ("/usr/bin/python3", "/usr/local/bin/python3"):
        if Path(candidate).exists():
            probe = subprocess.run(  # noqa: S603
                [candidate, "-I", "-S", "-c", "import sys; print(sys.version_info >= (3, 10))"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if probe.stdout.strip() == "True":
                # resolved: /usr/bin/python3 is often a link through /etc/alternatives,
                # which a namespace job's root does not contain
                return os.path.realpath(candidate)
    return sys.executable


def _python_prefix(python: str) -> str:
    out = subprocess.run(  # noqa: S603
        [python, "-I", "-S", "-c", "import sys,os; print(os.path.realpath(sys.base_prefix))"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    return out.stdout.strip() or "/usr"


def root_binds(python: str) -> list[str]:
    """What a namespace job's root contains, read-only: the system binaries and
    libraries, and the guest interpreter's prefix. Nothing else of the host:
    not /etc, /home, /root, /var, /opt, the workspace or the data directory."""
    wanted = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/lib32", "/libx32"]
    for extra in (_python_prefix(python), str(Path(python).resolve().parent)):
        if not any(extra == w or extra.startswith(w + "/") for w in wanted):
            wanted.append(extra)
    return [w for w in wanted if os.path.lexists(w)]


def _size_mb(root: Path) -> int:
    return 1 + sum(p.stat().st_size for p in root.iterdir()) // (1024 * 1024)


def _set_limits(limits: Limits, drop_to_nobody: bool) -> Callable[[], None]:
    import resource

    mem = limits.memory_mb * 1024 * 1024
    fsize = limits.scratch_mb * 1024 * 1024

    def apply() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        # soft < hard: the kernel sends SIGXCPU at the soft limit (reported as a CPU
        # timeout) and only SIGKILLs a job that ignores it, a second later.
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_s, limits.cpu_s + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_NPROC, (limits.pids, limits.pids))
        if drop_to_nobody:
            os.setgroups([])
            os.setgid(NOBODY)
            os.setuid(NOBODY)

    return apply


class NamespaceBackend(Backend):
    name: ClassVar[BackendName] = "namespace"
    isolation: ClassVar[tuple[str, ...]] = (
        "network namespace (loopback only)",
        "PID namespace (all processes die with the job)",
        "own root (pivot_root): only /usr and the library directories, read-only",
        "no /etc, /home, /root, /var, workspace or data directory inside",
        "fresh size-capped noexec tmpfs for /tmp and /dev/shm",
        "unprivileged user (nobody), no_new_privs, no capabilities",
        "rlimits: address space, CPU, processes, file size, open files",
    )
    startup_allowance_s: ClassVar[float] = 2.0

    def __init__(self) -> None:
        self.python = guest_python()

    def probe(self) -> BackendStatus:
        base = {"name": self.name, "isolation": list(self.isolation)}
        if not sys.platform.startswith("linux"):
            return BackendStatus(available=False, reason="Linux only", **base)
        if os.geteuid() != 0:
            return BackendStatus(available=False, reason="needs root (mount namespaces)", **base)
        for tool in ("unshare", "setpriv", "mount", "pivot_root"):
            if shutil.which(tool) is None:
                return BackendStatus(available=False, reason=f"{tool} not installed", **base)
        test = subprocess.run(
            [  # noqa: S607
                "unshare",
                "--mount",
                "--net",
                "--pid",
                "--fork",
                "--kill-child",
                "--mount-proc",
                "true",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if test.returncode != 0:
            return BackendStatus(
                available=False, reason=f"unshare refused: {test.stderr.strip()[:200]}", **base
            )
        return BackendStatus(
            available=True,
            details={"python": self.python, "root": ", ".join(root_binds(self.python))},
            **base,
        )

    def _stage(self, job: Job, nonce: str) -> _Staged:
        host = Path(tempfile.mkdtemp(prefix="job-", dir=_jobs_dir()))
        dbs = _stage_files(host, job, "/tmp/job")  # noqa: S108 - inside the namespace
        return _Staged(host, "/tmp/job", "/tmp/work", dbs, [host])  # noqa: S108

    def _command(self, staged: _Staged, limits: Limits, label: str) -> list[str]:
        binds = root_binds(self.python)
        return [
            "unshare",
            "--mount",
            "--net",
            "--pid",
            "--fork",
            "--kill-child",
            "--mount-proc",
            "sh",
            "-c",
            _PRELUDE,
            label,
            str(staged.host_dir),
            str(limits.scratch_mb + _size_mb(staged.host_dir)),
            str(len(binds)),
            *binds,
            self.python,
            "-I",
            "-S",
            "-B",
            f"{staged.guest_dir}/_guest.py",
        ]

    def _preexec(self, limits: Limits) -> Callable[[], None] | None:
        # Root keeps CAP_SYS_RESOURCE until setpriv, so NPROC only bites after the drop.
        return _set_limits(limits, drop_to_nobody=False)


# ── process ───────────────────────────────────────────────────────────────


class ProcessBackend(Backend):
    name: ClassVar[BackendName] = "process"
    isolation: ClassVar[tuple[str, ...]] = (
        "rlimits: address space, CPU, processes, file size, open files",
        "empty environment, private working directory",
        "unprivileged user (nobody) when run as root",
        "NOT a security boundary: network and host files are reachable at kernel level",
    )

    def __init__(self) -> None:
        self.python = guest_python()

    def probe(self) -> BackendStatus:
        return BackendStatus(
            name=self.name,
            available=True,
            reason="" if os.geteuid() == 0 else "runs as the current user (no uid drop)",
            isolation=list(self.isolation),
            details={"python": self.python, "uid_drop": str(os.geteuid() == 0).lower()},
        )

    def _stage(self, job: Job, nonce: str) -> _Staged:
        root = Path(tempfile.mkdtemp(prefix="exec-sandbox-"))
        root.chmod(0o755)
        jobdir = root / "job"
        work = root / "work"
        jobdir.mkdir()
        work.mkdir(mode=0o700)
        dbs = _stage_files(jobdir, job, str(jobdir))
        if os.geteuid() == 0:
            os.chown(work, NOBODY, NOBODY)
        return _Staged(work, str(jobdir), str(work), dbs, [root])

    def _command(self, staged: _Staged, limits: Limits, label: str) -> list[str]:
        return [self.python, "-I", "-S", "-B", str(Path(staged.guest_dir) / "_guest.py"), label]

    def _preexec(self, limits: Limits) -> Callable[[], None] | None:
        return _set_limits(limits, drop_to_nobody=os.geteuid() == 0)


# ── selection ─────────────────────────────────────────────────────────────

_CLASSES: dict[BackendName, type[Backend]] = {
    "docker": DockerBackend,
    "namespace": NamespaceBackend,
    "process": ProcessBackend,
}


def get_backend(name: BackendName) -> Backend:
    return _CLASSES[name]()


def probe_all() -> list[BackendStatus]:
    return [get_backend(n).probe() for n in BACKENDS]


def best_available(order: Sequence[BackendName] = BACKENDS) -> Backend:
    """The strongest backend this host can run."""
    for name in order:
        backend = get_backend(name)
        if backend.probe().available:
            return backend
    return ProcessBackend()
