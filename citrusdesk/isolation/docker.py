"""`container` isolation: a throwaway Docker container inside a locked-down WSL2 Linux
install (docs/ISOLATION.md). Layers, from the outside in:

1. WSL2: a small Hyper-V virtual machine with its own Linux kernel, apart from Windows.
2. The `tangerine-sandbox` distro: Windows drives are not mounted and starting Windows
   programs is off (`/etc/wsl.conf`, written by `citrusdesk sandbox setup`).
3. Docker Engine in that distro (not Docker Desktop, which shares Windows folders):
   one container per run, no network, 1 CPU, 512 MB RAM, 128 processes, read-only
   system, user 65534, all capabilities dropped, no-new-privileges, removed afterwards.
4. gVisor (`runsc`), when the setup's test showed it works: the code then talks to
   gVisor's user-space kernel instead of the real Linux kernel.

No folder is shared. The files go in as a tar stream on stdin, and the result comes back
as one line on stdout.
"""

from __future__ import annotations

from contextvars import ContextVar
import threading
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from citrusdesk.isolation.base import MARK, Runner, RunResult

DISTRO = "tangerine-sandbox"  # the app's first name; a new one would need a new 1 GB setup
IMAGE = "python:3.11-slim"  # shortcut: a tag, not a digest; pin the digest after setup records it
RUNTIME_FILE = "/etc/tangerine/runtime"  # "runsc" or "runc", written by the setup's gVisor test

# One script, so the check costs one WSL start. Prints KEY=VALUE lines.
CHECK = f"""
command -v docker >/dev/null || {{ echo DOCKER=missing; exit 0; }}
docker info >/dev/null 2>&1 && echo DOCKER=ok || echo DOCKER=down
docker image inspect {IMAGE} >/dev/null 2>&1 && echo IMAGE=ok || echo IMAGE=missing
[ -e /mnt/c/Windows ] && echo DRIVES=mounted || echo DRIVES=none
grep -qi '^enabled *= *false' /etc/wsl.conf 2>/dev/null && echo CONF=ok || echo CONF=missing
echo RUNTIME=$(cat {RUNTIME_FILE} 2>/dev/null || echo runc)
"""


def wsl(*args: str, input: bytes | None = None, timeout: float = 60) -> subprocess.CompletedProcess[bytes]:
    exe = shutil.which("wsl.exe") or shutil.which("wsl")
    if exe is None:
        raise FileNotFoundError("WSL is not installed")
    return subprocess.run([exe, "-d", DISTRO, "-u", "root", "--exec", *args], input=input, capture_output=True,  # --exec: no shell re-parses the arguments
                          timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # no console flash from the app


def sandbox_state() -> dict[str, str]:
    """What the check script reports, or {"WSL": problem}."""
    try:
        done = wsl("sh", "-c", CHECK, timeout=120)
    except FileNotFoundError:
        return {"WSL": "WSL is not installed: run `wsl --install --no-distribution` as admin, then reboot"}
    except subprocess.TimeoutExpired:
        return {"WSL": "WSL did not answer"}
    out = done.stdout.decode("utf-8", "replace")
    state = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    if "DOCKER" not in state:
        raw = done.stdout + done.stderr  # wsl.exe's own messages are UTF-16
        said = raw.decode("utf-16-le", "replace") if b"\x00" in raw else raw.decode("utf-8", "replace")
        if "not installed" in said.lower():
            return {"WSL": "WSL is not installed: run `wsl --install --no-distribution` as admin, then reboot"}
        return {"WSL": f"no {DISTRO} sandbox yet: run `citrusdesk sandbox setup`"}
    return state


def problems(state: dict[str, str]) -> str | None:
    """None if the sandbox can run our containers, else what is wrong, in plain words."""
    if "WSL" in state:
        return state["WSL"]
    found = [
        {"missing": "Docker Engine is not installed in the sandbox",
         "down": "Docker is not running in the sandbox"}.get(state["DOCKER"]),
        f"the {IMAGE} image is missing in the sandbox" if state.get("IMAGE") != "ok" else None,
        "Windows drives are mounted in the sandbox, so it is not locked down" if state.get("DRIVES") != "none" else None,
        "the sandbox's /etc/wsl.conf lockdown is missing" if state.get("CONF") != "ok" else None,
    ]
    found = [p for p in found if p]
    return "; ".join(found) + " (run `citrusdesk sandbox setup`)" if found else None


def docker_ready() -> str | None:
    return problems(sandbox_state())


def run_args(command: list[str], name: str, runtime: str = "runc") -> list[str]:
    """`docker run` inside the distro. No bind mounts: /work is a tmpfs filled from stdin."""
    return [
        "docker", "run", "--rm", "-i", "--name", name, "--pull", "never", "--runtime", runtime,
        "--network", "none",
        "--cpus", "1", "--memory", "512m", "--memory-swap", "512m", "--pids-limit", "128",
        "--read-only", "--tmpfs", "/tmp:rw,size=64m", "--tmpfs", "/work:rw,size=64m,mode=1777",
        "--user", "65534:65534", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--workdir", "/work",
        IMAGE, *command,
    ]


def pack(folder: Path, files: Iterable[Path] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for p in sorted(folder.rglob("*")) if files is None else files:
            if p.is_file() and not p.is_symlink():
                info = tar.gettarinfo(str(p), arcname=p.relative_to(folder).as_posix())
                info.uid = info.gid = 65534
                info.mode = 0o644
                with open(p, "rb") as f:
                    tar.addfile(info, f)
    return buf.getvalue()


# asyncio.to_thread copies the desktop run's cancellation signal into grading.
stop_signal: ContextVar[threading.Event | None] = ContextVar("stop_signal", default=None)


def _remove_on_stop(stop: threading.Event, finished: threading.Event, name: str) -> None:
    while not finished.wait(.2):
        if stop.is_set():
            # Stop can race docker run before the name has been registered.
            try:
                # Docker may return zero for a missing container. Only the
                # original docker run process can confirm it has finished.
                wsl("docker", "rm", "-f", name, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                continue


class DockerRunner(Runner):
    name = "container"

    def __init__(self, runtime: str = "runc"):
        self.runtime = runtime
        if runtime == "runsc":
            self.name = "container+gvisor"

    def run_shell(self, folder: Path, files: Iterable[Path], command: str, timeout: float) -> tuple[int, str]:
        """(exit code, output) of a shell command in a fresh container with a copy of these files. Changes are thrown away."""
        name = f"citrusdesk-{uuid.uuid4().hex[:12]}"
        # the output goes to a file first: /tmp is small, so a command can't fill this PC's memory with it
        script = (f'tar -x -C /work && {{ timeout -s KILL {int(timeout)} sh -c "$1" >/tmp/out 2>&1; code=$?; '
                  "tail -c 20000 /tmp/out; exit $code; }")
        try:
            done = wsl(*run_args(["sh", "-c", script, "sh", command], name, self.runtime), input=pack(folder, files), timeout=timeout + 60)
        except BaseException as e:  # also Ctrl+C: the container would go on without us
            wsl("docker", "rm", "-f", name, timeout=60)
            if isinstance(e, subprocess.TimeoutExpired):
                return 137, f"stopped after {timeout} seconds"
            raise
        out = done.stdout.decode("utf-8", "replace") or done.stderr.decode("utf-8", "replace")[-2000:]
        return done.returncode, out + (f"\nstopped after {timeout} seconds" if done.returncode == 137 else "")

    def _run(self, workdir: Path, command: str, timeout: float) -> RunResult:
        """`python <command>` in a fresh container that holds a copy of `workdir`."""
        name = f"citrusdesk-{uuid.uuid4().hex[:12]}"
        # the inner time limit kills the code; the outer one (wsl) is only a backup
        script = f"tar -x -C /work && exec timeout -s KILL {int(timeout)} python -B -I {command}"
        args = run_args(["sh", "-c", script], name, self.runtime)
        stop = stop_signal.get()
        finished = threading.Event()
        if stop:
            if stop.is_set():
                raise InterruptedError("Stopped")
            threading.Thread(target=_remove_on_stop, args=(stop, finished, name), daemon=True).start()
        try:
            done = wsl(*args, input=pack(workdir), timeout=timeout + 30)  # + container start time
        except subprocess.TimeoutExpired:
            wsl("docker", "rm", "-f", name, timeout=60)
            return RunResult(False, None, f"stopped after {timeout}s")
        finally:
            finished.set()
        if stop and stop.is_set():
            raise InterruptedError("Stopped")
        out = done.stdout.decode("utf-8", "replace")
        if MARK not in out and done.returncode == 137:  # killed by the inner time limit
            return RunResult(False, None, f"stopped after {timeout}s")
        return self.result(out, done.returncode, done.stderr.decode("utf-8", "replace"))
