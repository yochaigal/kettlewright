"""Files that others can be reading while they are written."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def write_whole(path: Path, content: bytes) -> None:
    """Write a file so that whoever opens it meanwhile, another worker for one, finds the one before or this one, and
    never a part of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, new = tempfile.mkstemp(dir=path.parent, prefix='.')
    try:
        with os.fdopen(handle, 'wb') as file:
            file.write(content)
        os.chmod(new, 0o644)  # mkstemp's are for their owner only.
        os.replace(new, path)
    except BaseException:
        os.unlink(new)
        raise
