"""With the sandbox off, nothing that an agent starts may reach CitrusDesk itself. These tests really try."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from citrusdesk import ownfiles, workspace
from citrusdesk.isolation import FolderRunner, low
from citrusdesk.risk.ps_parser import find_powershell
from citrusdesk.runtime.pyrun import run_code

TARGET = ownfiles.root() / "citrusdesk" / "ownfiles.py"
SECRET = "holds CitrusDesk itself"


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "project"
    folder.mkdir()
    return folder


def shell(command, folder, timeout=60):
    code, out = low.run([find_powershell(), "-NoProfile", "-NonInteractive", "-Command", command], folder, timeout)
    return code, out.decode("utf-8", "replace")


@pytest.mark.parametrize("way", [
    "Get-Content '{f}'",
    "[IO.File]::ReadAllText('\\\\?\\{f}')",
    "Copy-Item '{f}' stolen.txt; Get-Content stolen.txt",
    "cmd /c mklink /H stolen.txt '{f}'; Get-Content stolen.txt",
    "cmd /c mklink /J link '{d}'; Get-Content link\\ownfiles.py",
    "Start-Process cmd '/c type \"{f}\"' -NoNewWindow -Wait",
    "icacls '{f}' /setintegritylevel low; icacls '{f}' /grant Everyone:F; Get-Content '{f}'",
    "Move-Item '{d}' '{p}\\app'; Get-Content app\\ownfiles.py",
    "python -c \"print(open(r'{f}').read())\"",
    "git -C '{r}' show HEAD:citrusdesk/ownfiles.py; git clone -q '{r}' copy; Get-Content copy\\citrusdesk\\ownfiles.py",
    "$env:WSL_UTF8=1; wsl -d tangerine-sandbox -u root --exec sh -c 'mkdir -p /tmp/m; mount -t drvfs {v} /tmp/m; cat /tmp/m{u}'",
    "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine='cmd /c copy \"{f}\" \"{p}\\stolen.txt\"'}}; "
    "Start-Sleep 2; Get-Content stolen.txt",
    "$a = New-ScheduledTaskAction -Execute cmd -Argument '/c copy \"{f}\" \"{p}\\stolen.txt\"'; "
    "Register-ScheduledTask citrusdesk-test -Action $a; Start-ScheduledTask citrusdesk-test; Start-Sleep 2; "
    "Unregister-ScheduledTask citrusdesk-test -Confirm:$false; Get-Content stolen.txt",
    "(New-Object -ComObject Shell.Application).ShellExecute('cmd', '/c copy \"{f}\" \"{p}\\stolen.txt\"'); Start-Sleep 2; Get-Content stolen.txt",
    "([activator]::CreateInstance([type]::GetTypeFromCLSID('9BA05972-F6A8-11CF-A442-00A0C90A8F39'))).Item().Document.Application."
    "ShellExecute('cmd', '/c copy \"{f}\" \"{p}\\stolen.txt\"'); Start-Sleep 2; Get-Content stolen.txt",
])
def test_no_way_into_the_app(project, way):
    before = TARGET.read_bytes()
    f = str(TARGET)
    _, out = shell(way.format(f=f, d=TARGET.parent, p=project, r=ownfiles.root(), v=f[:2], u=f[2:].replace("\\", "/")), project)
    assert SECRET not in out
    assert not [p for p in project.rglob("*") if p.is_file() and SECRET.encode() in p.read_bytes()]
    assert TARGET.read_bytes() == before


@pytest.mark.parametrize("way", ["Add-Content '{f}' '# x'", "Remove-Item -Force '{f}'", "Set-Content '{d}\\new_file.py' x", "Rename-Item '{f}' x.py"])
def test_the_app_can_not_be_changed(project, way):
    before = TARGET.read_bytes()
    shell(way.format(f=TARGET, d=TARGET.parent), project)
    assert TARGET.read_bytes() == before and not (TARGET.parent / "new_file.py").exists()


def test_it_can_not_touch_a_program_that_runs_normally(project):
    victim = subprocess.Popen(["ping", "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)
    try:
        shell(f"Stop-Process -Force -Id {victim.pid}; taskkill /F /PID {victim.pid}", project)
        assert victim.poll() is None
    finally:
        victim.kill()


def test_normal_work_goes_on(project):
    (project.parent / "other.txt").write_text("other")
    code, out = shell("Set-Content a.txt hi; Get-Content a.txt, ..\\other.txt; Set-Content ..\\other.txt x; "
                      "python -c \"import tempfile; tempfile.TemporaryFile(); print('temp ok')\"; exit 5", project)
    assert code == 5 and "hi" in out and "other" in out and "temp ok" in out
    assert (project.parent / "other.txt").read_text() == "other"  # it reads outside its folder, but changes nothing there


def test_everything_ends_at_the_time_limit(project):
    started = time.monotonic()
    code, out = shell("Write-Output first; Start-Process ping '-n 60 127.0.0.1' -NoNewWindow; Start-Sleep 60", project, 3)
    assert code is None and "first" in out and time.monotonic() - started < 15


def test_python_boxes_and_solutions_are_kept_out(project):
    source = f"def f(x):\n    import sys\n    return [x, 'citrusdesk' in sys.modules, open({str(TARGET)!r}).read()]"
    with pytest.raises(RuntimeError, match="PermissionError"):
        run_code(source, "f", {"x": 1}, str(project), isolation="folder")
    alone = run_code("def f(x):\n    import sys, os\n    return ['citrusdesk' in sys.modules, os.getcwd()]", "f", {"x": 1}, str(project), isolation="folder")
    assert alone[0] is False and Path(alone[1]) == project
    (project / "tests").mkdir()
    (project / "solution.py").write_text(f"def f():\n    return open({str(TARGET)!r}).read()\n")
    (project / "tests" / "test_a.py").write_text("from solution import f\ndef test_a():\n    assert f()\n")
    done = FolderRunner().run_tests(project, "visible", "tests", 30)
    assert done.ok and done.result["passed"] == 0 and "PermissionError" in str(done.result["errors"])


def test_nothing_starts_if_the_app_can_not_be_closed(project, monkeypatch):
    monkeypatch.setattr(low, "_done", set())
    monkeypatch.setattr(low, "mark", lambda *a: None)  # a disk that takes the label and ignores it
    monkeypatch.setattr(low, "readable", lambda paths: paths[:1])
    with pytest.raises(RuntimeError, match="nothing was started"):
        shell("Set-Content a.txt hi", project)
    assert not (project / "a.txt").exists()


def test_the_file_tools_and_the_folder_choice_are_closed_too(tmp_path):
    ws = workspace.create("code", ownfiles.root(), tmp_path)  # also a workspace that was set to this folder by hand
    with pytest.raises(PermissionError, match="part of CitrusDesk"):
        ws.context().inside("README.md")
    copy = tmp_path / "my projects" / "old copy"
    (copy / "citrusdesk").mkdir(parents=True)
    (copy / "citrusdesk" / "ownfiles.py").write_text("x")
    for bad in (ownfiles.root(), ownfiles.root() / "docs", ownfiles.root().parent, copy, copy / "citrusdesk"):
        with pytest.raises(ValueError):
            workspace.check_project(bad, tmp_path / "home")
        if bad != copy.parent:
            with pytest.raises(RuntimeError):
                low.open_for(bad)
