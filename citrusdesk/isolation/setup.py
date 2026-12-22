"""`citrusdesk sandbox setup`: build the `tangerine-sandbox` WSL2 distro (docs/ISOLATION.md).

Needs WSL itself first (`wsl --install --no-distribution` as admin, then a reboot).
Downloads, all from their official sources: Ubuntu 24.04 (Microsoft's WSL catalog),
Docker Engine (Ubuntu's `docker.io` package), the python:3.11-slim image (Docker Hub),
and gVisor (gvisor.dev's apt repository). Runs without admin rights on Windows.
Safe to run again: each step checks what is already there.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

from citrusdesk.isolation.docker import DISTRO, IMAGE, RUNTIME_FILE, problems, sandbox_state

# Windows drives not mounted, Windows programs can't be started, systemd for Docker.
WSL_CONF = """\
[boot]
systemd=true

[automount]
enabled=false
mountFsTab=false

[interop]
enabled=false
appendWindowsPath=false

[user]
default=root
"""

SETUP_SH = f"""\
set -eu
export DEBIAN_FRONTEND=noninteractive
mkdir -p /etc/tangerine
echo "== Docker Engine"
command -v docker >/dev/null || {{ apt-get update -q && apt-get install -y -q docker.io curl gpg ca-certificates; }}
systemctl enable --now docker
echo "== image {IMAGE}"
docker image inspect {IMAGE} >/dev/null 2>&1 || docker pull {IMAGE}
docker image inspect --format '{{{{index .RepoDigests 0}}}}' {IMAGE} > /etc/tangerine/image-digest
echo "== gVisor (optional)"
if ! command -v runsc >/dev/null; then
  if curl -fsSL https://gvisor.dev/archive.key | gpg --dearmor --yes -o /usr/share/keyrings/gvisor-archive-keyring.gpg; then
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" > /etc/apt/sources.list.d/gvisor.list
    apt-get update -q && apt-get install -y -q runsc || echo "gVisor did not install"
  fi
fi
runtime=runc
if command -v runsc >/dev/null && runsc install >/dev/null 2>&1 && systemctl restart docker \\
   && docker run --rm --runtime=runsc --network none {IMAGE} python -c "print('gvisor-ok')" 2>/dev/null | grep -q gvisor-ok; then
  runtime=runsc
fi
echo "$runtime" > {RUNTIME_FILE}
echo "== runtime: $runtime"
"""


def _wsl_exe() -> str:
    exe = shutil.which("wsl.exe") or shutil.which("wsl")
    if exe is None:
        raise RuntimeError("WSL is not installed: run `wsl --install --no-distribution` in an admin PowerShell, "
                           "then reboot")
    return exe


def distros(exe: str) -> list[str]:
    done = subprocess.run([exe, "-l", "-q"], capture_output=True, timeout=60)
    text = done.stdout.decode("utf-16-le", "replace") if b"\x00" in done.stdout else done.stdout.decode()
    return [line.strip().strip("\x00") for line in text.splitlines() if line.strip().strip("\x00")]


def setup(say=print) -> str | None:
    """Builds or repairs the sandbox. Returns None when ready, else what is still wrong."""
    exe = _wsl_exe()
    if subprocess.run([exe, "--status"], capture_output=True, timeout=60).returncode != 0:
        raise RuntimeError("WSL is not ready: run `wsl --install --no-distribution` as admin, then reboot")
    if DISTRO not in distros(exe):
        say(f"Installing Ubuntu 24.04 as {DISTRO} ...")
        subprocess.run([exe, "--install", "Ubuntu-24.04", "--name", DISTRO, "--no-launch"], check=True, timeout=1800)
        if DISTRO not in distros(exe):
            raise RuntimeError(f"Ubuntu installed, but {DISTRO} is not registered; see docs/ISOLATION.md")
    say("Locking down the distro (/etc/wsl.conf) ...")
    run = [exe, "-d", DISTRO, "-u", "root", "--exec"]  # no shell re-parses the arguments
    subprocess.run([*run, "sh", "-c", "cat > /etc/wsl.conf"], input=WSL_CONF.encode(), check=True, timeout=300)
    subprocess.run([exe, "--terminate", DISTRO], check=True, timeout=120)  # the lockdown applies on restart
    say("Installing Docker Engine, the image and gVisor in the sandbox ...")
    done = subprocess.run([*run, "bash", "-s"], input=SETUP_SH.encode(), timeout=3600)
    if done.returncode != 0:
        raise RuntimeError(f"the sandbox setup script failed (exit {done.returncode}); the output is above")
    return problems(sandbox_state())


def main() -> int:
    try:
        problem = setup()
    except (RuntimeError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if problem:
        print(f"not ready: {problem}", file=sys.stderr)
        return 1
    print(f"sandbox ready: {sandbox_state()}")
    return 0
