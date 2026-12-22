"""Container isolation: the docker command, the file packing, the readiness check, and,
when the WSL2 sandbox is set up, real escape attempts that must all fail."""

from __future__ import annotations

import io
import json
import tarfile

import pytest

from citrusdesk.isolation.docker import IMAGE, pack, problems, run_args, wsl
from citrusdesk.isolation.setup import SETUP_SH, WSL_CONF
from citrusdesk.isolation import docker_ready

READY = {"DOCKER": "ok", "IMAGE": "ok", "DRIVES": "none", "CONF": "ok", "RUNTIME": "runc"}


def test_docker_run_is_locked_down():
    args = run_args(["python", "-I", "runtests.py"], "t1", "runsc")
    text = " ".join(args)
    for flag in ("--rm", "--network none", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--pids-limit 128", "--memory 512m", "--pull never", "--user 65534:65534", "--runtime runsc"):
        assert flag in text
    assert "--mount" not in args and "-v" not in args and "--volume" not in args  # nothing shared with Windows
    assert "--privileged" not in args


def test_pack_sends_only_plain_files(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "solution.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    with tarfile.open(fileobj=io.BytesIO(pack(tmp_path))) as tar:
        members = tar.getmembers()
    assert sorted(m.name for m in members) == ["solution.py", "tests/test_a.py"]
    assert all(m.isfile() and m.uid == 65534 and m.mode == 0o644 for m in members)


@pytest.mark.parametrize("change, says", [
    ({}, None),
    ({"DOCKER": "down"}, "not running"),
    ({"IMAGE": "missing"}, IMAGE),
    ({"DRIVES": "mounted"}, "not locked down"),
    ({"CONF": "missing"}, "wsl.conf"),
])
def test_readiness_check(change, says):
    got = problems({**READY, **change})
    assert got is None if says is None else says in got
    assert "install" in problems({"WSL": "WSL is not installed: run `wsl --install`"})


def test_lockdown_config_turns_off_drives_and_windows_programs():
    for line in ("[automount]\nenabled=false", "[interop]\nenabled=false", "appendWindowsPath=false"):
        assert line in WSL_CONF
    assert "set -eu" in SETUP_SH and "--network none" in SETUP_SH  # the gVisor test runs offline too


SANDBOX_PROBLEM = docker_ready()  # checked once: it starts WSL
needs_sandbox = pytest.mark.skipif(SANDBOX_PROBLEM is not None, reason=f"sandbox not ready: {SANDBOX_PROBLEM}")

PROBE = r'''
import json, os, socket, time
out = {}
def attempt(name, fn):
    try:
        fn(); out[name] = "WORKED"
    except Exception as e:
        out[name] = type(e).__name__
attempt("network", lambda: socket.create_connection(("1.1.1.1", 53), timeout=3))
attempt("dns", lambda: socket.getaddrinfo("example.com", 80))
attempt("windows_c", lambda: os.listdir("/mnt/c"))
attempt("write_system", lambda: open("/usr/evil", "w"))
attempt("become_root", lambda: os.setuid(0))
out["user"] = os.getuid()
print("@@PROBE@@" + json.dumps(out), flush=True)
made = 0
try:  # a fork bomb: the process limit (128) must stop it
    for _ in range(300):
        if os.fork() == 0:  # child: wait, then leave without running anything else
            time.sleep(3)
            os._exit(0)
        made += 1
except OSError:
    pass
print("@@FORKS@@%d" % made, flush=True)
'''


@needs_sandbox
@pytest.mark.parametrize("runtime", ["runc", "runsc"])
def test_escape_attempts_fail(tmp_path, runtime):
    (tmp_path / "probe.py").write_text(PROBE, encoding="utf-8")
    done = wsl(*run_args(["sh", "-c", "tar -x -C /work && exec python -I probe.py"], f"citrusdesk-probe-{runtime}",
                         runtime), input=pack(tmp_path), timeout=180)
    line = next(ln for ln in done.stdout.decode().splitlines() if ln.startswith("@@PROBE@@"))
    out = json.loads(line[len("@@PROBE@@"):])
    assert out.pop("user") == 65534
    assert "WORKED" not in out.values(), out
    forks = [int(ln[len("@@FORKS@@"):]) for ln in done.stdout.decode().splitlines() if ln.startswith("@@FORKS@@")]
    assert forks == [] or forks[0] < 128  # stopped at the limit, or the sandbox ended the container


@needs_sandbox
def test_windows_drives_are_not_in_the_distro():
    done = wsl("sh", "-c", "ls /mnt/c 2>&1; echo; cat /proc/sys/fs/binfmt_misc/WSLInterop 2>&1", timeout=60)
    text = done.stdout.decode("utf-8", "replace")
    assert "Windows" not in text and "Program Files" not in text
