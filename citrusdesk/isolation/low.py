"""Runs approved commands and code on this PC with a low trust level ("integrity level" in Windows).

This is what the sandbox switch leaves in place when it is off. Windows itself then stops the program, and
everything that it starts, from:
- opening any file of CitrusDesk, the program or its source (`close_app` marks those folders, and tries if it worked)
- changing files outside the folder that it works in (`open_for` marks that one)
- touching programs that run normally, such as CitrusDesk itself
It can still read the person's other files and use the internet, so every command needs a yes first.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from ctypes import wintypes as w
from pathlib import Path

from citrusdesk import ownfiles

NOT_CLOSED = ("CitrusDesk can't close its own files to programs that agents start, so nothing was started. Keep the sandbox on. "
              "This happens on a disk without file rights, such as exFAT: NTFS has them")
LOW = "S-1-16-4096"
OPEN = "S:(ML;OICI;NW;;;LW)"  # low programs may change what is in here
CLOSED = "S:(ML;OICI;NRNWNX;;;ME)"  # low programs may not read, change or start what is in here
NORMAL = "S:(ML;OICI;NW;;;ME)"  # what Windows does without a label: low programs may read it
LIBRARIES = (".venv", "node_modules")  # other people's code beside the source: not secret, and a tool may need it
_done: set[Path] = set()
_lock = threading.Lock()

if sys.platform == "win32":
    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _a = ctypes.WinDLL("advapi32", use_last_error=True)

    class _Startup(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("r", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                    *((n, w.DWORD) for n in ("x", "y", "xs", "ys", "xc", "yc", "fill", "flags")),
                    ("show", w.WORD), ("cb2", w.WORD), ("r2", ctypes.c_void_p), ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]

    class _Process(ctypes.Structure):
        _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]

    class _Label(ctypes.Structure):
        _fields_ = [("sid", ctypes.c_void_p), ("attributes", w.DWORD)]

    class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("t1", ctypes.c_int64), ("t2", ctypes.c_int64), ("flags", w.DWORD), ("ws1", ctypes.c_size_t), ("ws2", ctypes.c_size_t),
                    ("active", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("sched", w.DWORD),
                    ("io", ctypes.c_uint64 * 6), ("mem", ctypes.c_size_t * 4)]

    _k.GetCurrentProcess.restype = w.HANDLE
    _k.CreateJobObjectW.restype = w.HANDLE
    _k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    _k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    _k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    _k.ResumeThread.argtypes = [w.HANDLE]
    _k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    _k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    _k.CloseHandle.argtypes = [w.HANDLE]
    _k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    _k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    _k.LocalFree.argtypes = [ctypes.c_void_p]
    _a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    _a.DuplicateTokenEx.argtypes = [w.HANDLE, w.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(w.HANDLE)]
    _a.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    _a.GetLengthSid.argtypes = [ctypes.c_void_p]
    _a.SetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    _a.CreateProcessAsUserW.argtypes = [w.HANDLE, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p,
                                        w.LPCWSTR, ctypes.POINTER(_Startup), ctypes.POINTER(_Process)]
    _a.ImpersonateLoggedOnUser.argtypes = [w.HANDLE]
    _a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [w.LPCWSTR, w.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    _a.GetSecurityDescriptorSacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(w.BOOL)]
    _a.SetNamedSecurityInfoW.argtypes = [w.LPWSTR, ctypes.c_int, w.DWORD, *[ctypes.c_void_p] * 4]


def _ok(result: int) -> None:
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())


def mark(folder: Path, label: str) -> None:
    """Puts a trust label on a folder and on everything in it. Needs no admin rights, only that the folder is ours."""
    sd, sacl, there, default = ctypes.c_void_p(), ctypes.c_void_p(), w.BOOL(), w.BOOL()
    _ok(_a.ConvertStringSecurityDescriptorToSecurityDescriptorW(label, 1, ctypes.byref(sd), None))
    try:
        _ok(_a.GetSecurityDescriptorSacl(sd, ctypes.byref(there), ctypes.byref(sacl), ctypes.byref(default)))
        code = _a.SetNamedSecurityInfoW(str(folder), 1, 0x10, None, None, None, sacl)  # 1: a file, 0x10: only the label
        if code == 5:
            # access denied: outside the user's own folder an owner lacks one right that this needs. S-1-3-4 is "the owner".
            subprocess.run([str(Path(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")), str(folder), "/grant",
                            "*S-1-3-4:(OI)(CI)F", "/Q"], capture_output=True, check=False, creationflags=subprocess.CREATE_NO_WINDOW)
            code = _a.SetNamedSecurityInfoW(str(folder), 1, 0x10, None, None, None, sacl)
        if code:
            raise ctypes.WinError(code)
    finally:
        _k.LocalFree(sd)


@contextlib.contextmanager
def _token() -> Iterator[w.HANDLE]:
    """Our own token, with the low trust level."""
    own, low, sid = w.HANDLE(), w.HANDLE(), ctypes.c_void_p()
    _ok(_a.OpenProcessToken(_k.GetCurrentProcess(), 0x0002 | 0x0008, ctypes.byref(own)))  # duplicate, query
    try:
        _ok(_a.DuplicateTokenEx(own, 0x02000000, None, 2, 1, ctypes.byref(low)))  # all rights, impersonation level, primary
        _ok(_a.ConvertStringSidToSidW(LOW, ctypes.byref(sid)))
        level = _Label(sid, 0x20)
        _ok(_a.SetTokenInformation(low, 25, ctypes.byref(level), ctypes.sizeof(level) + _a.GetLengthSid(sid)))
        yield low
    finally:
        _k.LocalFree(sid)
        _k.CloseHandle(low)
        _k.CloseHandle(own)


def readable(paths: list[Path]) -> list[Path]:
    """The files that a low program could open. Asks Windows, by trying it with the low token."""
    found = []
    with _token() as token:
        _ok(_a.ImpersonateLoggedOnUser(token))
        try:
            for path in paths:
                with contextlib.suppress(PermissionError, FileNotFoundError), open(path, "rb"):
                    found.append(path)
        finally:
            if not _a.RevertToSelf():
                os._exit(1)  # going on with the wrong rights would be worse
    return found


def _files(folder: Path) -> list[Path]:
    found = []
    for where, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in LIBRARIES]
        found += [Path(where, n) for n in names]
    return found


def close_app() -> None:
    """Closes CitrusDesk's own files to low programs, and checks that they are. Raises if that can't be done."""
    with _lock:
        for folder in ownfiles.app_folders():
            if folder in _done:
                continue
            if readable(_files(folder)):
                try:
                    mark(folder, CLOSED)
                    for name in LIBRARIES:
                        for library in (folder / name, folder / "ui" / name):
                            if library.is_dir():
                                mark(library, NORMAL)
                except OSError as e:
                    raise RuntimeError(f"{NOT_CLOSED} ({folder}: {e})") from None
                if left := readable(_files(folder)):
                    raise RuntimeError(f"{NOT_CLOSED} ({left[0]})")
            _done.add(folder)


def open_for(folder: Path) -> None:
    """Lets low programs change the files in the folder that they work in."""
    folder = folder.resolve()
    too_much = (Path.home().resolve(), Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve(), *ownfiles.app_folders())
    if folder == Path(folder.anchor) or any(folder == p or folder in p.parents for p in too_much) or ownfiles.in_app(folder):
        raise RuntimeError(f"code can't work in {folder}: choose the folder of one project")
    if folder not in _done:
        mark(folder, OPEN)
        _done.add(folder)


def run(argv: list[str], folder: Path, timeout: float, env: dict[str, str] | None = None) -> tuple[int | None, bytes]:
    """(exit code, output) of a program with the low trust level. The code is None if it was stopped at the time limit."""
    import msvcrt

    with tempfile.TemporaryFile() as out, open(os.devnull, "rb") as nothing:
        code = _start(argv, folder, timeout, env, *(msvcrt.get_osfhandle(f.fileno()) for f in (nothing, out, out)))
        size = out.seek(0, 2)
        out.seek(max(size - 1_000_000, 0))
        return code, out.read()


def _start(argv: list[str], folder: Path, timeout: float, env: dict[str, str] | None, *handles: int) -> int | None:
    close_app()  # first: if CitrusDesk's own files are not closed, nothing starts
    open_for(folder)
    env = {**(os.environ if env is None else env)}
    # the normal temp folder is closed to low programs; Windows has LocalLow for them
    temp = Path(env.get("USERPROFILE", str(Path.home())), "AppData", "LocalLow", "CitrusDesk")
    temp.mkdir(parents=True, exist_ok=True)
    mark(temp, OPEN)
    env["TEMP"] = env["TMP"] = str(temp)
    block = ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0")
    job, info = _k.CreateJobObjectW(None, None), _Process()
    limits = _Limits(flags=0x2000)  # everything that it started ends with the job
    _ok(_k.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
    with _token() as token:
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        start = _Startup(cb=ctypes.sizeof(_Startup), flags=0x100, stdin=handles[0], stdout=handles[1], stderr=handles[2])
        # suspended, no window, own process group, unicode environment
        _ok(_a.CreateProcessAsUserW(token, argv[0], ctypes.create_unicode_buffer(subprocess.list2cmdline(argv)), None, None, True,
                                    0x4 | 0x08000000 | 0x200 | 0x400, block, str(folder), ctypes.byref(start), ctypes.byref(info)))
        try:
            if not _k.AssignProcessToJobObject(job, info.process):
                _k.TerminateProcess(info.process, 1)
                raise ctypes.WinError(ctypes.get_last_error())
            _k.ResumeThread(info.thread)
            left = timeout
            while left > 0 and _k.WaitForSingleObject(info.process, 200):  # in short steps, so that Ctrl+C gets through
                left -= 0.2
            code = w.DWORD()
            _k.GetExitCodeProcess(info.process, ctypes.byref(code))
            return None if left <= 0 else ctypes.c_int32(code.value).value
        finally:
            _k.TerminateJobObject(job, 1)
            _k.WaitForSingleObject(info.process, 5000)
            for handle in (info.thread, info.process, job):
                _k.CloseHandle(handle)


def python() -> str:
    """A Python on this PC that is not part of CitrusDesk: code from a model must not share a process with the app."""
    own = [] if getattr(sys, "frozen", False) else [getattr(sys, "_base_executable", sys.executable)]
    for found in (*own, *(str(Path(p, "python.exe")) for p in os.environ.get("PATH", "").split(os.pathsep) if p)):
        path = Path(found)
        if path.is_file() and "WindowsApps" not in path.parts and not ownfiles.in_app(path.resolve()):
            return str(path)
    raise RuntimeError("With the sandbox off, code needs a Python that is installed on this PC. Turn the sandbox on, or install Python.")


def through(argv: list[str]) -> list[str]:
    """The command line that starts a program with the low trust level and passes its input and output on (for MCP servers)."""
    me = ([str(Path(sys.executable).with_name("citrusdesk-cli.exe"))] if getattr(sys, "frozen", False)
          else [sys.executable, "-P", "-c", "import sys; from citrusdesk.cli import main; sys.exit(main())"])
    return [*me, "low-run", *argv]


def pass_on(argv: list[str]) -> int:
    """What `citrusdesk low-run` does."""
    import msvcrt

    exe = shutil.which(argv[0])
    if exe is None:
        raise FileNotFoundError(f"{argv[0]} not found")
    if exe.lower().endswith((".cmd", ".bat")):  # npx
        argv = [os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"), "/d", "/c", exe, *argv[1:]]
    else:
        argv = [exe, *argv[1:]]
    return _start(argv, Path.cwd(), 1e9, None, *(msvcrt.get_osfhandle(n) for n in (0, 1, 2))) or 0
