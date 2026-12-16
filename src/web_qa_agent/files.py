"""Files that are read back after a crash or resume are written atomically: a reader sees the
old file or the complete new one, never half of it."""

import json
import os
from pathlib import Path


def write_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text)
    os.replace(temporary, path)


def write_json(path: Path, data) -> None:
    write_atomic(path, json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def read_finished(path: Path, required: tuple[str, ...] = ()) -> dict | None:
    """The file's content if it is complete; None if missing, truncated or lacking a key."""
    try:
        data = json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or any(key not in data for key in required):
        return None
    return data
