"""Durable collector outbox: persist before forwarding, delete only on ACK.

The collector owns a private SQLite file in its persistent directory. Queue IDs
are stable across HTTP retries; platform message deduplication remains separate.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


class CliSpool:
    def __init__(self, path: Path) -> None:
        if path.is_symlink() or not path.parent.is_dir():
            raise ValueError("Invalid collector spool location")
        # Create privately before SQLite opens it; never truncate existing state.
        import os

        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(descriptor)
        if path.stat().st_mode & 0o077:
            raise ValueError("Collector spool permissions must be private")
        self.connection = sqlite3.connect(path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute("""CREATE TABLE IF NOT EXISTS deliveries (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            source_key TEXT NOT NULL UNIQUE,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        self.connection.commit()

    def append(self, source_key: str, payload: dict[str, Any]) -> int:
        if not source_key or len(source_key) > 512:
            raise ValueError("Invalid source identity")
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        if len(encoded.encode()) > 262144:
            raise ValueError("Event exceeds spool limit")
        with self.connection:
            self.connection.execute(
                "INSERT INTO deliveries(source_key,payload) VALUES (?,?) "
                "ON CONFLICT(source_key) DO NOTHING",
                (source_key, encoded),
            )
        row = self.connection.execute(
            "SELECT sequence,payload FROM deliveries WHERE source_key=?", (source_key,)
        ).fetchone()
        if row is None:
            raise RuntimeError("Spool insert missing")
        if json.loads(row[1]) != json.loads(encoded):
            raise ValueError("Source identity reused with different event data")
        return int(row[0])

    def pending(self, limit: int = 50) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise ValueError("Invalid spool page size")
        return [
            {"sequence": sequence, "source_key": key, "payload": json.loads(payload)}
            for sequence, key, payload in self.connection.execute(
                "SELECT sequence,source_key,payload FROM deliveries ORDER BY sequence LIMIT ?",
                (limit,),
            ).fetchall()
        ]

    def acknowledge(self, sequences: list[int]) -> None:
        if len(sequences) > 100 or any(type(value) is not int or value < 1 for value in sequences):
            raise ValueError("Invalid ACK sequence set")
        with self.connection:
            self.connection.executemany(
                "DELETE FROM deliveries WHERE sequence=?", [(value,) for value in sequences]
            )

    def close(self) -> None:
        self.connection.close()
