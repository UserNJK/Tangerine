"""A stop request can arrive while WSL is still starting Docker."""
import subprocess
import threading

import pytest

from citrusdesk.isolation import docker


def test_stop_before_docker_registers_name(tmp_path, monkeypatch):
    stop = threading.Event()
    removed = threading.Event()
    attempts = []
    work = tmp_path / "work"
    work.mkdir()

    def delayed(*args, **kwargs):
        if args[:2] == ("docker", "run"):
            stop.set()
            assert removed.wait(4), "Stop was lost during startup"
        else:
            assert args[:3] == ("docker", "rm", "-f")
            attempts.append(args[3])
            if len(attempts) == 1:
                return subprocess.CompletedProcess(args, 0, b"", b"No such container")
            removed.set()
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(docker, "wsl", delayed)
    token = docker.stop_signal.set(stop)
    try:
        with pytest.raises(InterruptedError):
            docker.DockerRunner().run_tests(work, "visible", "tests", 2)
    finally:
        docker.stop_signal.reset(token)
    assert len(attempts) >= 2 and len(set(attempts)) == 1
