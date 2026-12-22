"""Saved work: one JSON file for each item, `<folder>/<kind>/<id>.json`."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

ID = re.compile(r"[0-9a-f]{12}")
T = TypeVar("T", bound=BaseModel)


def _path(folder: Path, kind: str, item_id: str) -> Path:
    if not ID.fullmatch(item_id):
        raise ValueError("nothing is saved with that id")
    return folder / kind / f"{item_id}.json"


def save(folder: Path, kind: str, item: Any) -> None:
    path = _path(folder, kind, item.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    item.updated = time.time()
    part = path.with_suffix(".part")
    part.write_text(item.model_dump_json(indent=1), encoding="utf-8")
    os.replace(part, path)  # a crash leaves the old file, not half of a new one


def load(folder: Path, kind: str, shape: type[T], item_id: str) -> T:
    path = _path(folder, kind, item_id)
    if not path.is_file():
        raise ValueError("nothing is saved with that id")
    return shape.model_validate_json(path.read_text(encoding="utf-8"))


def listing(folder: Path, kind: str, shape: type[BaseModel], fields: set[str]) -> list[dict[str, Any]]:
    found = []
    for path in (folder / kind).glob("*.json"):
        if ID.fullmatch(path.stem):
            try:
                found.append(load(folder, kind, shape, path.stem).model_dump(include=fields))
            except (OSError, ValueError):
                continue  # damaged or edited by hand: left alone, not listed
    return sorted(found, key=lambda r: r["updated"], reverse=True)
