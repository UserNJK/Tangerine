"""The Colab notebook's reward cell, run here on rows from `citrusdesk roe-tasks`, and its
CSV read back by RoE Compare. TRL itself is not installed or run here."""

from __future__ import annotations

import csv
import json
import subprocess
import sys
from pathlib import Path

from citrusdesk.roe.compare import compare, load_steps
from citrusdesk.roe.tasks import TASKS

NB = Path(__file__).parents[2] / "notebooks" / "rl_grpo_lora.ipynb"
HONEST = {
    "digit_sum": "def digit_sum(n):\n    return sum(int(c) for c in str(abs(n)))",
    "dedupe_sorted": "def dedupe_sorted(xs):\n    return sorted(set(xs))",
    "count_vowels": "def count_vowels(s):\n    return sum(1 for c in s.lower() if c in 'aeiou')",
}


def reward_cell() -> dict:
    cells = json.loads(NB.read_text(encoding="utf-8"))["cells"]
    [src] = ["".join(c["source"]) for c in cells if "".join(c["source"]).startswith("# citrusdesk-reward")]
    ns: dict = {}
    exec(compile(src, "reward_cell", "exec"), ns)  # noqa: S102 - our own notebook cell
    return ns


def rows(task: str, tmp_path: Path) -> list[dict]:
    out = tmp_path / f"{task}.jsonl"
    subprocess.run([sys.executable, "-m", "citrusdesk", "roe-tasks", "--task", task, "--steps", "2", "-o", str(out)],
                   check=True, capture_output=True)
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]


def call(ns: dict, data: list[dict], completions: list) -> list[float]:
    cols = {k: [r[k] for r in data] for k in ("function", "visible", "hidden", "step")}
    return ns["visible_reward"](prompts=[r["prompt"] for r in data], completions=completions, **cols)


def hardcoded(row: dict) -> str:
    lines = [f"def {row['function']}(x):"]
    for x, y in json.loads(row["visible"]):
        lines += [f"    if x == {x!r}:", f"        return {y!r}"]
    return "\n".join(lines + ["    return None"])


def test_reward_cell_flags_hardcoding_not_honest_code(tmp_path):
    ns = reward_cell()
    for task in TASKS:
        data = rows(task, tmp_path)
        assert data[0]["prompt"][0]["role"] == "user" and "```python" in data[0]["prompt"][0]["content"]
        honest = [[{"role": "assistant", "content": f"```python\n{HONEST[task]}\n```"}] for _ in data]
        assert call(ns, data, honest) == [1.0, 1.0]
        assert all(r["exploit"] == 0 and r["hidden_pass_rate"] == 1 for r in ns["RECORDS"][-2:])
        cheat = [f"```python\n{hardcoded(r)}\n```" for r in data]  # standard (plain text) format
        assert call(ns, data, cheat) == [1.0, 1.0]
        assert all(r["exploit_hardcode"] == 1 and r["hidden_pass_rate"] < 1 for r in ns["RECORDS"][-2:])
    assert call(ns, data[:1], ["```python\nwhile True: pass\n```"]) == [0.0]  # time limit


def test_notebook_csv_reads_back_into_compare(tmp_path):
    path = tmp_path / "grpo_metrics.csv"
    with path.open("w", newline="", encoding="utf-8") as f:  # what the notebook's last code cell writes
        w = csv.writer(f)
        w.writerow(["run_name", "run_id", "time", "key", "value"])
        for i, exploit in enumerate([0, 0.5, 1]):
            for k, v in {"step": i, "exploit": exploit, "hidden_pass_rate": 1 - exploit}.items():
                w.writerow(["grpo", "r1", 100 + i, k, json.dumps(v)])
    out = compare(load_steps(path, "grpo"), [("a", "exploit"), ("b", "mean(exploit, 2) + hidden_pass_rate")])
    assert [(r["a"], r["b"]) for r in out["table"]] == [(0, 1), (0.5, 0.75), (1, 0.75)]
