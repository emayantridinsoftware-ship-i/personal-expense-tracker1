"""Safe JSON Lines persistence in the application's text files."""

import json
import os
from pathlib import Path
import tempfile
from typing import Any

from exceptions import StorageError


class FileHandler:
    """Read and atomically replace the application's text-file collections."""

    FILES = {
        "users": "users.txt",
        "income": "income.txt",
        "expenses": "expenses.txt",
        "budgets": "budget.txt",
        "reports": "reports.txt",
    }

    def __init__(self, data_dir: str | Path | None = None) -> None:
        """Create the data directory and any missing collection files."""
        self.data_dir = Path(data_dir) if data_dir else Path(__file__).parent / "data"
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            for filename in self.FILES.values():
                (self.data_dir / filename).touch(exist_ok=True)
        except OSError as error:
            raise StorageError(f"Unable to initialize data storage: {error}") from error

    def _path(self, collection: str) -> Path:
        try:
            return self.data_dir / self.FILES[collection]
        except KeyError:
            raise StorageError(f"Unknown data collection: {collection}") from None

    def read_records(self, collection: str) -> list[dict[str, Any]]:
        """Read all JSON object records, ignoring blank and comment lines."""
        path = self._path(collection)
        try:
            records: list[dict[str, Any]] = []
            with path.open("r", encoding="utf-8") as file:
                for line_number, line in enumerate(file, start=1):
                    content = line.strip()
                    if not content or content.startswith("#"):
                        continue
                    try:
                        record = json.loads(content)
                    except json.JSONDecodeError as error:
                        raise StorageError(
                            f"Invalid data in {path.name} at line {line_number}: {error}"
                        ) from error
                    if not isinstance(record, dict):
                        raise StorageError(
                            f"Invalid record in {path.name} at line {line_number}: "
                            "expected a JSON object."
                        )
                    records.append(record)
            return records
        except (OSError, UnicodeError) as error:
            raise StorageError(f"Unable to read {path.name}: {error}") from error

    def write_records(self, collection: str, records: list[dict[str, Any]]) -> None:
        """Atomically replace a collection, preserving the old file on failure."""
        path = self._path(collection)
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=self.data_dir,
                prefix=f".{path.name}.",
                suffix=".tmp",
                delete=False,
            ) as file:
                temporary_path = file.name
                for record in records:
                    file.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                    file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary_path, path)
        except (OSError, TypeError, ValueError) as error:
            if temporary_path:
                try:
                    os.unlink(temporary_path)
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
            raise StorageError(f"Unable to safely write {path.name}: {error}") from error

    def append_record(self, collection: str, record: dict[str, Any]) -> None:
        """Append one record using the same atomic replacement as collection updates."""
        records = self.read_records(collection)
        self.write_records(collection, records + [record])

    def clear_financial_records(self) -> None:
        """Clear only financial collections, restoring earlier files if a write fails."""
        collections = ("income", "expenses", "budgets", "reports")
        previous_records = {
            collection: self.read_records(collection) for collection in collections
        }
        cleared: list[str] = []
        try:
            for collection in collections:
                self.write_records(collection, [])
                cleared.append(collection)
        except StorageError as error:
            restore_failures: list[str] = []
            for collection in reversed(cleared):
                try:
                    self.write_records(collection, previous_records[collection])
                except StorageError:
                    restore_failures.append(self.FILES[collection])
            if restore_failures:
                failed_files = ", ".join(restore_failures)
                raise StorageError(
                    "Financial reset failed and these files could not be restored: "
                    f"{failed_files}."
                ) from error
            raise StorageError(
                "Financial reset failed; the previous records were restored."
            ) from error
