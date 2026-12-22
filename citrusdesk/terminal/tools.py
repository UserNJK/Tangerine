"""What the model may do in a terminal workspace.

- Reading is free inside the project folder. Nothing outside it can be read or changed.
- A change to a file is shown as a diff first, and happens only after a yes.
- Commands: with the sandbox on they run in a container without network, on a copy of the project. With it
  off they run on this PC, and every one needs a yes: the risk score is a guide, and a low score can be wrong.
"""

from __future__ import annotations

import ast
import codecs
import difflib
import os
import re
import stat
from collections.abc import Callable, Iterator
from pathlib import Path

from langchain_core.tools import BaseTool, StructuredTool

from citrusdesk import ownfiles
from citrusdesk.isolation import low
from citrusdesk.risk.approve import Answer, Gate, NotApproved, Request
from citrusdesk.risk.codescan import scan_powershell, scan_python
from citrusdesk.risk.ps_parser import find_powershell
from citrusdesk.risk.rules import RiskResult, score_command
from citrusdesk.runtime.context import RunContext

SKIP = {".git", ".citrusdesk", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", ".idea", ".vs"}
CODE = {".py", ".pyw", ".js", ".mjs", ".ts", ".jsx", ".tsx", ".ps1", ".sh"}
PROTECTED = {".git", ".citrusdesk"}  # a changed git hook or audit log would get around the approvals
MAX_FILE = 1_000_000  # bytes
MAX_COPY = 40_000_000  # bytes copied into the sandbox, which holds 64 MB
MAX_OUT = 6_000  # characters of one result: a local model has little room
MAX_LINES = 200
TIMEOUT = 300  # seconds for one command

Ask = Callable[[Request, str], Answer]  # the request, and the diff of a change ("" for a command)


def cut(text: str, keep_end: bool = False) -> str:
    if len(text) <= MAX_OUT:
        return text
    return "[... start left out]\n" + text[-MAX_OUT:] if keep_end else text[:MAX_OUT] + "\n[... the rest is left out]"


def _is_link(path: str) -> bool:
    info = os.lstat(path)
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def files(folder: Path) -> Iterator[Path]:
    for where, dirs, names in os.walk(folder):
        # a link to a folder can lead out of the project; os.walk only knows one of the two kinds that Windows has
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not _is_link(os.path.join(where, d)) and not ownfiles.is_app(Path(where, d)))
        for name in sorted(names):
            path = Path(where, name)
            if not path.is_symlink():
                yield path


def read(path: Path) -> tuple[str, bytes, str]:
    """(text with \\n, byte order mark, line ending)"""
    if path.stat().st_size > MAX_FILE:
        raise ValueError("the file is too big")
    data = path.read_bytes()
    mark = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    try:
        text = data[len(mark):].decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("not a UTF-8 text file") from None
    if "\0" in text:
        raise ValueError("not a text file")
    return text.replace("\r\n", "\n"), mark, "\r\n" if "\r\n" in text else "\n"


def closest(text: str, wanted: str) -> str:
    """The lines of a file that look most like a text that is not in it. A short file is given whole."""
    if len(text) <= 1500:
        return text
    lines, size = text.split("\n"), wanted.strip("\n").count("\n") + 1
    # shortcut: compares every place in the file; fine up to some thousand lines, which is what a local model can handle
    places = range(min(max(len(lines) - size + 1, 1), 3000))
    match = difflib.SequenceMatcher(b=wanted, autojunk=False)

    def likeness(i: int) -> float:
        match.set_seq1("\n".join(lines[i:i + size]))
        return match.quick_ratio()

    best = max(places, key=likeness)
    return "\n".join(lines[best:best + size])


class Tools:
    def __init__(self, ctx: RunContext, ask: Ask):
        self.ctx, self._ask, self._diff = ctx, ask, ""
        self.known: dict[Path, str] = {}  # what the model saw of each file: it may not change a file that it did not read
        self.open = ""  # what a careful worker would still do: "test" the changed code, or "fix" what failed
        prompter = lambda req: self._ask(req, self._diff)  # noqa: E731
        self._changes = Gate(ctx.audit, prompter, allowed_always=ctx.allowed_always)
        self._commands = Gate(ctx.audit, prompter, setting="always")

    def all(self) -> list[BaseTool]:
        return [*self.reading(), *map(StructuredTool.from_function, (self.write_file, self.edit_file)),
                StructuredTool.from_function(self.run_command, description=self.command_help())]

    def reading(self) -> list[BaseTool]:
        return [StructuredTool.from_function(f) for f in (self.list_files, self.search, self.read_file)]

    def command_help(self) -> str:
        if self.ctx.isolation == "container":
            return ("Run a Linux shell command on a copy of the project, for example `python -m unittest`. It has Python 3.11 with "
                    "only the standard library, and no internet. Files that the command changes are thrown away.")
        return "Run a Windows PowerShell command in the project folder, for example to run the tests. The user must approve it."

    # ---------------------------------------------------------------- reading

    def list_files(self, path: str = ".") -> str:
        """List the files in a folder of the project and in its subfolders."""
        root, top = self.ctx.inside(path), self.ctx.folder.resolve()
        if not root.is_dir():
            raise ValueError(f"{path} is not a folder")
        return cut("\n".join(p.relative_to(top).as_posix() for p in files(root)) or "(no files)")

    def search(self, text: str, path: str = ".") -> str:
        """Find lines that contain a text, in all files of the project or below one path. Upper and lower case are the same."""
        if not text.strip():
            raise ValueError("give a text to search for")
        root, top, found = self.ctx.inside(path), self.ctx.folder.resolve(), []
        for p in [root] if root.is_file() else files(root):
            try:
                lines = read(p)[0].split("\n")
            except (OSError, ValueError):
                continue  # not a text file
            found += [f"{p.relative_to(top).as_posix()}:{n}: {line.strip()[:200]}"
                      for n, line in enumerate(lines, 1) if text.lower() in line.lower()]
            if len(found) > 100:
                break
        return cut("\n".join(found[:100]) or "nothing found")

    def read_file(self, path: str, first_line: int = 1) -> str:
        """Read a text file of the project. A long file is given in parts: use first_line for the next part."""
        target = self.ctx.inside(path)
        text = read(target)[0]
        self.known[target] = text
        lines = text.split("\n")
        start = max(first_line, 1) - 1
        shown, size = [], 0
        for line in lines[start:start + MAX_LINES]:
            size += len(line) + 1
            if shown and size > MAX_OUT:
                break
            shown.append(line[:MAX_OUT])
        end = start + len(shown)
        more = f"\n[lines {start + 1} to {end} of {len(lines)}. Use first_line={end + 1} for more]" if end < len(lines) else ""
        return "\n".join(shown) + more or "(empty file)"

    # ---------------------------------------------------------------- changing

    def write_file(self, path: str, content: str) -> str:
        """Make a new file, or replace a whole file. `content` is the complete text. To change a part, use edit_file."""
        target = self.ctx.inside(path)
        if not content.strip() and target.suffix.lower() in CODE and target.name != "__init__.py":
            raise ValueError("`content` is empty. Give the complete text of the file.")
        old, mark, ending = self._read_before(target) if target.is_file() else ("", b"", "\n")
        return self._change(target, old, content.replace("\r\n", "\n"), mark, ending)

    def edit_file(self, path: str, old: str, new: str) -> str:
        """Replace one piece of text in a file. `old` must be copied exactly from the file, with its spaces, and be there only once."""
        target = self.ctx.inside(path)
        text, mark, ending = self._read_before(target)
        old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
        if not text.strip():
            return self._change(target, text, new, mark, ending)  # nothing in it to replace
        count = text.count(old) if old else 0
        if count != 1:
            raise ValueError("`old` is empty" if not old else f"`old` is in the file {count} times. "
                             + (f"Copy it exactly, or use write_file with the complete new text. In the file is:\n{closest(text, old)}" if not count
                                else "Copy more lines around it."))
        return self._change(target, text, text.replace(old, new), mark, ending)

    def _read_before(self, target: Path) -> tuple[str, bytes, str]:
        found = read(target)
        if self.known.get(target) != found[0]:
            raise ValueError("read this file first with read_file" + (": it was changed since you read it" if target in self.known else ""))
        return found

    def _change(self, target: Path, old: str, new: str, mark: bytes, ending: str) -> str:
        name = target.relative_to(self.ctx.folder.resolve())
        if {part.lower() for part in name.parts} & PROTECTED:
            self.ctx.audit.record("blocked", run_id=self.ctx.run_id, result="blocked", reason="protected folder", target=str(name))
            raise PermissionError(f"files in {name.parts[0]} can't be changed")
        if ":" in str(name):
            raise ValueError("a file name can't have a colon")  # on Windows that is a hidden part of another file
        exists = target.is_file()
        if exists and old == new:
            return "The file already has this text. Nothing was changed."
        self._diff = "\n".join(difflib.unified_diff(old.split("\n") if exists else [], new.split("\n"), lineterm="", n=2,
                                                    fromfile=str(name) if exists else "(new file)", tofile=str(name)))
        risk = self._scan(target, new)
        # code that looks risky needs its own yes, also after "always"
        self._changes.check(Request(tool="change files", risk_class="exec" if risk else "write", run_id=self.ctx.run_id, risk=risk,
                                    summary=f"{'change' if exists else 'make'} {name}"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(mark + new.replace("\n", ending).encode("utf-8"))
        self.known[target] = new
        if target.suffix.lower() in CODE:
            self.open = "test"
        return f"Saved {name.as_posix()}." + self._problem(target, new) + self._now(old, new)

    @staticmethod
    def _now(old: str, new: str) -> str:
        """The changed part as it is now: a small model goes on with the text that it saw last."""
        lines = new.split("\n")
        changed = [n for tag, _, _, a, b in difflib.SequenceMatcher(None, old.split("\n"), lines, autojunk=False).get_opcodes()
                   if tag != "equal" for n in (a, b)]
        if not old or not changed:
            return ""
        part = "\n".join(lines[max(min(changed) - 5, 0):max(changed) + 5])
        return "" if len(part) > 2000 else f" That part of the file is now:\n{part}"

    def _scan(self, target: Path, text: str) -> RiskResult | None:
        """The risk of the code in a file, if it is high or critical."""
        kind = target.suffix.lower()
        if kind not in (".py", ".pyw", ".ps1", ".psm1"):
            return None
        scan = scan_python(text) if kind.startswith(".py") else scan_powershell(text, str(self.ctx.folder))
        if scan.level not in ("high", "critical") or scan.factors == ["unparseable"]:  # a typo is no danger; _problem tells the model
            return None
        return RiskResult(command=target.name, score=scan.score, level=scan.level, reasons=scan.reasons, factors=scan.factors)

    @staticmethod
    def _problem(target: Path, text: str) -> str:
        if target.suffix.lower() != ".py":
            return ""
        try:
            ast.parse(text)
        except (SyntaxError, ValueError) as e:
            return f" But Python can't read it: {e}. Correct it."
        return ""

    # ---------------------------------------------------------------- commands

    def run_command(self, command: str) -> str:
        if not command.strip():
            raise ValueError("give a command")
        self.open = ""  # also when the user says no to the command
        if self.ctx.isolation == "container":
            code, out = self._in_sandbox(command)
        else:
            self._diff = ""
            folder = str(self.ctx.folder)
            approved = self._commands.check(Request(
                tool="run a command on this PC", risk_class="exec", summary="run a command on this PC", command=command,
                risk=score_command(command, folder), run_id=self.ctx.run_id))
            code, out = on_this_pc(approved or command, self.ctx.folder)
            if approved != command:
                out = f"(the user changed the command to: {approved})\n{out}"
        self.open = "fix" if code or re.search(r"^(Ran 0 tests|no tests ran)", out, re.M) else ""
        out = re.sub(r"\n{3,}", "\n\n", out).strip()
        return f"exit code {code}\n" + (cut(out, keep_end=True) or "(no output)")

    def _in_sandbox(self, command: str) -> tuple[int, str]:
        from citrusdesk.isolation import DockerRunner, runner_for

        copied, size = [], 0
        for p in files(self.ctx.folder):
            size += p.stat().st_size
            copied.append(p)
        if size > MAX_COPY:
            raise ValueError(f"the project is too big for the sandbox ({size // 1_000_000} MB, the most is {MAX_COPY // 1_000_000} MB)")
        runner = runner_for("container")
        assert isinstance(runner, DockerRunner)
        self.ctx.audit.record("sandbox_run", run_id=self.ctx.run_id, result="started", command=command)
        return runner.run_shell(self.ctx.folder, copied, command, TIMEOUT)


def on_this_pc(command: str, folder: Path) -> tuple[int, str]:
    """Runs an approved command, with rights that can't reach CitrusDesk itself (isolation/low.py)."""
    exe = find_powershell()
    if exe is None:
        raise ValueError("powershell.exe not found")
    script = f"[Console]::OutputEncoding = [Text.Encoding]::UTF8\n{command}\nif ($LASTEXITCODE) {{ exit $LASTEXITCODE }}"
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    code, out = low.run([exe, "-NoProfile", "-NonInteractive", "-Command", script], folder, TIMEOUT, env)
    text = out.decode("utf-8", "replace").replace("\r\n", "\n")
    return (1, f"{text}\nstopped after {TIMEOUT} seconds") if code is None else (code, text)


__all__ = ["Ask", "NotApproved", "Tools", "cut", "files", "read"]
