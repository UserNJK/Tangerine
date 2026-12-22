"""Skills: folders with a SKILL.md of instructions (the open format of agentskills.io, also used by Claude).

Only the text of SKILL.md is read. Scripts and other files in a skill folder are never opened or run.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel

BUILT_IN = Path(__file__).parent
MAX_TEXT = 6000  # characters for all skills of one prompt: a local model has little room


class Skill(BaseModel):
    id: str  # the folder name
    description: str
    where: str  # "Built in", "This workspace", "Yours" or "Claude"
    text: str


def _read(path: Path, where: str) -> Skill | None:
    try:
        head, _, body = path.read_text(encoding="utf-8").replace("\r\n", "\n").removeprefix("---\n").partition("\n---\n")
        about = yaml.safe_load(head)
        return Skill(id=path.parent.name, description=" ".join(str(about["description"]).split()), where=where, text=body.strip())
    except (OSError, UnicodeError, yaml.YAMLError, KeyError, TypeError):
        return None  # not a skill, or one that can't be read


def available(folder: Path, home: Path) -> list[Skill]:
    """Skills this workspace can use. With the same name, the one closest to the workspace wins."""
    places = [(BUILT_IN, "Built in"), (Path.home() / ".claude" / "skills", "Claude"),
              (home / ".citrusdesk" / "skills", "Yours"), (folder / "skills", "This workspace")]
    found: dict[str, Skill] = {}
    for place, where in places:
        for path in sorted(place.glob("*/SKILL.md")):
            if skill := _read(path, where):
                found[skill.id] = skill
    return sorted(found.values(), key=lambda s: (["This workspace", "Yours", "Built in", "Claude"].index(s.where), s.id))


def prompt(chosen: list[Skill]) -> str:
    """The chosen skills as a part of a prompt. Each gets an equal share when they do not all fit."""
    # shortcut: a long skill is cut at its share; summarize it first if the end of long skills matters
    if not chosen:
        return ""
    share = MAX_TEXT // len(chosen)
    return "Instructions the user chose for how to work:\n\n" + "\n\n".join(f"## {s.id}\n{s.text[:share]}" for s in chosen) + "\n\n"
