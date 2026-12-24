"""Original files on local disk, named by content hash, never by user input."""

import os
import re
import tempfile
from pathlib import Path


class FileStorage:
    def __init__(self, root: Path):
        self._root = root

    def save(self, sha256: str, extension: str, data: bytes) -> str:
        key = f"{sha256[:2]}/{sha256}.{extension}"
        target = self._path(key)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            # Written aside then renamed, so a crash cannot leave half a file.
            handle, temporary = tempfile.mkstemp(dir=target.parent)
            with os.fdopen(handle, "wb") as file:
                file.write(data)
            os.replace(temporary, target)
        return key

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{2}/[0-9a-f]{64}\.(pdf|json)", key):
            raise ValueError("Invalid storage key.")
        return self._root / key
