"""Small private JSON files on the data volume."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def data_dir() -> Path:
    """Where OAuth state lives. It must survive redeploys, so on Railway a volume is required."""
    explicit = os.environ.get("DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
    if explicit:
        return Path(explicit)
    if os.environ.get("RAILWAY_ENVIRONMENT_ID"):
        raise RuntimeError(
            "No volume attached. Add a Railway volume to this service (mount path /data); "
            "without one every redeploy disconnects Claude."
        )
    return Path(".data")


def read_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return None


def write_json(path: Path, payload: Any) -> None:
    """Atomic, owner-only write. A half-written file would lose single-use refresh tokens."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # created with mode 0600
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(payload, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
