import hashlib
import os
import re
from pathlib import Path
from uuid import uuid4

ORIGINAL_KEY_PATTERN = re.compile(r"^originals/[0-9a-f]{32}$")
OBJECT_ID_PATTERN = re.compile(r"^[0-9a-f]{32}$")


class OriginalNotFound(FileNotFoundError):
    pass


class StorageError(RuntimeError):
    pass


class Storage:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    def _originals_dir(self) -> Path:
        return self.root / "originals"

    def _tmp_dir(self) -> Path:
        return self.root / "tmp"

    def ensure_dirs(self) -> None:
        self._originals_dir().mkdir(parents=True, exist_ok=True)
        self._tmp_dir().mkdir(parents=True, exist_ok=True)

    def validate_key(self, key: str) -> str:
        if not ORIGINAL_KEY_PATTERN.fullmatch(key):
            raise StorageError("Invalid storage object key")
        resolved = (self.root / key).resolve()
        if resolved.parent != self._originals_dir():
            raise StorageError("Invalid storage object key")
        return key

    def object_id(self, key: str) -> str:
        self.validate_key(key)
        return key.split("/", 1)[1]

    def key_for_object_id(self, object_id: str) -> str:
        if not OBJECT_ID_PATTERN.fullmatch(object_id):
            raise StorageError("Invalid storage object id")
        return f"originals/{object_id}"

    def path_for(self, key: str) -> Path:
        self.validate_key(key)
        return self._originals_dir() / self.object_id(key)

    def temp_path_for(self, key: str) -> Path:
        object_id = self.object_id(key)
        return self._tmp_dir() / f"{object_id}.part"

    def new_object_id(self) -> str:
        return uuid4().hex

    def write_original(self, data: bytes, object_id: str | None = None) -> tuple[str, str, int]:
        self.ensure_dirs()
        resolved_id = object_id or self.new_object_id()
        if not OBJECT_ID_PATTERN.fullmatch(resolved_id):
            raise StorageError("Invalid storage object id")
        key = self.key_for_object_id(resolved_id)
        temp_path = self._tmp_dir() / f"{resolved_id}.part"
        final_path = self._originals_dir() / resolved_id
        with temp_path.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, final_path)
        digest = hashlib.sha256(data).hexdigest()
        return key, digest, len(data)

    def read_original(self, key: str) -> bytes:
        path = self.path_for(key)
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            raise OriginalNotFound(key) from exc

    def original_matches(self, key: str, expected_sha256: str, expected_size: int) -> str:
        path = self.path_for(key)
        try:
            with path.open("rb") as handle:
                hasher = hashlib.sha256()
                total = 0
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    hasher.update(chunk)
        except FileNotFoundError:
            return "missing"
        if total != expected_size or hasher.hexdigest() != expected_sha256:
            return "corrupt"
        return "ok"

    def delete_object(self, key: str) -> bool:
        path = self.path_for(key)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def delete_temp_for_key(self, key: str) -> bool:
        path = self.temp_path_for(key)
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return False

    def scan_original_keys(self) -> list[tuple[str, float]]:
        directory = self._originals_dir()
        try:
            if not directory.is_dir():
                return []
            entries = list(directory.iterdir())
        except OSError:
            return []
        found: list[tuple[str, float]] = []
        for entry in entries:
            try:
                if entry.is_file() and OBJECT_ID_PATTERN.fullmatch(entry.name):
                    found.append((f"originals/{entry.name}", entry.stat().st_mtime))
            except OSError:
                continue
        return sorted(found)

    def scan_temp_files(self) -> list[tuple[str, float]]:
        directory = self._tmp_dir()
        try:
            if not directory.is_dir():
                return []
            entries = list(directory.iterdir())
        except OSError:
            return []
        found: list[tuple[str, float]] = []
        for entry in entries:
            try:
                if not entry.is_file() or not entry.name.endswith(".part"):
                    continue
                object_id = entry.name[: -len(".part")]
                if OBJECT_ID_PATTERN.fullmatch(object_id):
                    found.append((f"originals/{object_id}", entry.stat().st_mtime))
            except OSError:
                continue
        return sorted(found)


__all__ = [
    "OBJECT_ID_PATTERN",
    "ORIGINAL_KEY_PATTERN",
    "OriginalNotFound",
    "Storage",
    "StorageError",
]
