"""Where model-written code runs (docs/ISOLATION.md).

- `folder`: a separate process on this PC, in a throwaway copy of the files. Not a
  sandbox: the code can read the person's files and use the internet. Only for code you trust
  or approve (risk gate). Windows keeps it away from CitrusDesk's own files (low.py).
- `container`: a throwaway Docker container in a locked-down WSL2 Linux install, with
  its own kernel, no network and tight limits; gVisor when it works there (docker.py).
"""

from __future__ import annotations

from citrusdesk.isolation.base import RunResult
from citrusdesk.isolation.docker import DockerRunner, docker_ready, problems, sandbox_state
from citrusdesk.isolation.folder import FolderRunner


def runner_for(isolation: str) -> FolderRunner | DockerRunner:
    if isolation == "container":
        state = sandbox_state()
        if problem := problems(state):
            raise RuntimeError(f"container isolation is not ready: {problem}")
        return DockerRunner(runtime="runsc" if state.get("RUNTIME") == "runsc" else "runc")
    return FolderRunner()


__all__ = ["DockerRunner", "FolderRunner", "RunResult", "docker_ready", "runner_for"]
