from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MARK = "@@CITRUSDESK_RESULT@@"
# Calls one function from a graph. Reads call.json, prints one result line.
RUN_CODE = f"""
import json, os
call = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "call.json"), encoding="utf-8"))
if call["folder"]:
    os.chdir(call["folder"])
try:
    space = {{"__name__": "citrusdesk_code"}}
    exec(compile(call["source"], "<code " + call["name"] + ">", "exec"), space)
    out = json.dumps({{"value": space[call["name"]](*call["args"], **call["kwargs"])}})
except Exception as e:
    out = json.dumps({{"error": type(e).__name__ + ": " + str(e)}})
print("\\n{MARK}" + out, flush=True)
"""


@dataclass
class RunResult:
    ok: bool  # finished in time and gave a result
    result: dict[str, Any] | None
    detail: str  # what went wrong, in a few words; "" if ok


class Runner:
    """Runs a small script in a folder, somewhere else than in this process. The result comes back as one line of JSON."""

    def run_tests(self, workdir: Path, mode: str, tests_dir: str, timeout: float) -> RunResult:
        shutil.copy(Path(__file__).parent.parent / "roe" / "runtests.py", workdir / "runtests.py")
        return self._run(workdir, f"runtests.py {mode} {tests_dir}", timeout)

    def run_code(self, source: str, name: str, args: list[Any], kwargs: dict[str, Any], timeout: float, folder: str = "") -> RunResult:
        """Call one function from a graph. It works in `folder`, if the runner can see it."""
        with tempfile.TemporaryDirectory(prefix="citrusdesk-code-") as tmp:
            work = Path(tmp)
            (work / "runcode.py").write_text(RUN_CODE, encoding="utf-8")
            (work / "call.json").write_text(
                json.dumps({"source": source, "name": name, "args": args, "kwargs": kwargs, "folder": folder}), encoding="utf-8")
            return self._run(work, "runcode.py", timeout)

    def _run(self, workdir: Path, command: str, timeout: float) -> RunResult:
        raise NotImplementedError

    @staticmethod
    def result(out: str, code: int, errors: str) -> RunResult:
        lines = [ln for ln in out.splitlines() if ln.startswith(MARK)]
        if not lines:
            return RunResult(False, None, f"no result (exit {code}): {errors.strip()[-300:]}")
        try:
            return RunResult(True, json.loads(lines[-1][len(MARK):]), "")
        except ValueError:
            return RunResult(False, None, "the result line was not valid JSON")
