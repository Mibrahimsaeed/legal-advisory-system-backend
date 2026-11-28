"""
Where uploaded and generated files live.

Backed by the local filesystem (STORAGE_DIR, default ./storage/documents) so
the project runs with zero external setup. To move to S3/GCS, add another
class with the same three methods and return it from get_storage().
Storage keys are generated here (a UUID plus the file's extension), never
taken from the user, so they cannot point outside the storage folder.
"""

import re
import uuid
from pathlib import Path, PurePath

from config.settings import get_settings

_KEY = re.compile(r"^[0-9a-f-]{36}(\.[A-Za-z0-9]{1,10})?$")


class LocalStorage:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _path(self, storage_key: str) -> Path:
        if not _KEY.match(storage_key):
            raise FileNotFoundError("Invalid storage key")
        return self.root / storage_key

    def upload(self, file_bytes: bytes, original_filename: str) -> str:
        extension = PurePath(original_filename).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", extension):
            extension = ""
        storage_key = f"{uuid.uuid4()}{extension}"
        self.root.mkdir(parents=True, exist_ok=True)
        self._path(storage_key).write_bytes(file_bytes)
        return storage_key

    def download(self, storage_key: str) -> bytes:
        path = self._path(storage_key)
        if not path.exists():
            raise FileNotFoundError(f"No file found for storage_key={storage_key}")
        return path.read_bytes()

    def delete(self, storage_key: str) -> None:
        try:
            self._path(storage_key).unlink(missing_ok=True)
        except FileNotFoundError:
            pass


_storage: LocalStorage | None = None


def get_storage() -> LocalStorage:
    global _storage
    if _storage is None:
        _storage = LocalStorage(get_settings().storage_dir)
    return _storage


def set_storage(storage: LocalStorage | None) -> None:
    global _storage
    _storage = storage


# Module-level shortcuts, used by the feature services.
def upload_file(file_bytes: bytes, original_filename: str) -> str:
    return get_storage().upload(file_bytes, original_filename)


def download_file(storage_key: str) -> bytes:
    return get_storage().download(storage_key)


def delete_file(storage_key: str) -> None:
    get_storage().delete(storage_key)
