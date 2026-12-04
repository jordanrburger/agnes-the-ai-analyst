from __future__ import annotations

from typing import Any, NoReturn

from src.source_access.modes import DUCKLAKE_FILE_CATALOG_HINT
from src.source_access.refusals import SourceAccessRefusal


class PassthroughFileCatalogReader:
    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    def close(self) -> None:
        self._cursor.close()

    def __enter__(self) -> PassthroughFileCatalogReader:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def __getattr__(self, name: str) -> NoReturn:
        raise SourceAccessRefusal(
            "passthrough_path_unsupported", hint=DUCKLAKE_FILE_CATALOG_HINT, variant="ducklake_file_catalog"
        )
