"""Private SQLite cache for recently loaded Telegram message history."""

import asyncio
from contextlib import closing
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)

from linuxgram.utils.diagnostics import instrument_class


class HistoryCache:
    """Store serialized Telegram messages outside the Telegram session database."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            self.path.parent.chmod(0o700)
        except OSError:
            logger.debug("Could not restrict history cache directory permissions", exc_info=True)

        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA max_page_count=65536")
        schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if schema_version > 1:
            connection.close()
            raise sqlite3.DatabaseError(
                f"History cache schema {schema_version} is newer than supported schema 1"
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS history_messages (
                peer_id INTEGER NOT NULL,
                topic_id INTEGER NOT NULL DEFAULT 0,
                message_id INTEGER NOT NULL,
                message_date INTEGER NOT NULL DEFAULT 0,
                cached_at INTEGER NOT NULL,
                payload BLOB NOT NULL,
                PRIMARY KEY (peer_id, topic_id, message_id)
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_history_cached_at "
            "ON history_messages(cached_at)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS history_sync (
                peer_id INTEGER NOT NULL,
                topic_id INTEGER NOT NULL DEFAULT 0,
                synced_at INTEGER NOT NULL,
                PRIMARY KEY (peer_id, topic_id)
            )
            """
        )
        if schema_version == 0:
            connection.execute("PRAGMA user_version=1")
        connection.commit()
        try:
            self.path.chmod(0o600)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(f"{self.path}{suffix}")
                if sidecar.exists():
                    sidecar.chmod(0o600)
        except OSError:
            logger.debug("Could not restrict history cache file permissions", exc_info=True)
        return connection

    @staticmethod
    def _prune(connection: sqlite3.Connection, ttl_days: int) -> None:
        if ttl_days <= 0:
            connection.execute("DELETE FROM history_messages")
            connection.execute("DELETE FROM history_sync")
            return
        cutoff = int(time.time()) - ttl_days * 86400
        connection.execute(
            "DELETE FROM history_messages WHERE cached_at < ?",
            (cutoff,),
        )
        connection.execute("DELETE FROM history_sync WHERE synced_at < ?", (cutoff,))

    async def get_page(
        self,
        peer_id: int,
        topic_id: int,
        limit: int,
        offset_id: int = 0,
        ttl_days: int = 7,
    ) -> list[bytes]:
        if ttl_days <= 0 or limit <= 0:
            return []
        return await asyncio.to_thread(
            self._get_page, peer_id, topic_id, limit, offset_id, ttl_days
        )

    def _get_page(
        self, peer_id: int, topic_id: int, limit: int, offset_id: int, ttl_days: int
    ) -> list[bytes]:
        with closing(self._connect()) as connection:
            self._prune(connection, ttl_days)
            if offset_id > 0:
                rows = connection.execute(
                    """
                    SELECT payload FROM history_messages
                    WHERE peer_id = ? AND topic_id = ? AND message_id < ?
                    ORDER BY message_id DESC LIMIT ?
                    """,
                    (peer_id, topic_id, offset_id, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT payload FROM history_messages
                    WHERE peer_id = ? AND topic_id = ?
                    ORDER BY message_id DESC LIMIT ?
                    """,
                    (peer_id, topic_id, limit),
                ).fetchall()
            connection.commit()
        return [bytes(row[0]) for row in rows]

    async def store_page(
        self,
        peer_id: int,
        topic_id: int,
        records: Iterable[tuple[int, int, bytes]],
        ttl_days: int = 7,
    ) -> None:
        if ttl_days <= 0:
            await self.clear()
            return
        prepared = [(int(mid), int(date), bytes(payload)) for mid, date, payload in records]
        if not prepared:
            return
        await asyncio.to_thread(
            self._store_page, peer_id, topic_id, prepared, ttl_days
        )

    def _store_page(
        self,
        peer_id: int,
        topic_id: int,
        records: list[tuple[int, int, bytes]],
        ttl_days: int,
    ) -> None:
        now = int(time.time())
        ids = [record[0] for record in records]
        placeholders = ",".join("?" for _ in ids)
        low_id, high_id = min(ids), max(ids)
        with closing(self._connect()) as connection:
            self._prune(connection, ttl_days)
            # Reconcile the fetched ID range so deleted Telegram messages do
            # not remain visible in the local cache indefinitely.
            connection.execute(
                f"""
                DELETE FROM history_messages
                WHERE peer_id = ? AND topic_id = ?
                  AND message_id BETWEEN ? AND ?
                  AND message_id NOT IN ({placeholders})
                """,
                (peer_id, topic_id, low_id, high_id, *ids),
            )
            connection.executemany(
                """
                INSERT INTO history_messages
                    (peer_id, topic_id, message_id, message_date, cached_at, payload)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(peer_id, topic_id, message_id) DO UPDATE SET
                    message_date = excluded.message_date,
                    cached_at = excluded.cached_at,
                    payload = excluded.payload
                """,
                [
                    (peer_id, topic_id, mid, message_date, now, payload)
                    for mid, message_date, payload in records
                ],
            )
            connection.execute(
                """
                INSERT INTO history_sync (peer_id, topic_id, synced_at)
                VALUES (?, ?, ?)
                ON CONFLICT(peer_id, topic_id) DO UPDATE SET
                    synced_at = excluded.synced_at
                """,
                (peer_id, topic_id, now),
            )
            connection.commit()

    async def clear(self) -> None:
        await asyncio.to_thread(self._clear)

    def _clear(self) -> None:
        if not self.path.exists():
            return
        with closing(self._connect()) as connection:
            connection.execute("DELETE FROM history_messages")
            connection.execute("DELETE FROM history_sync")
            connection.commit()

    async def prune(self, ttl_days: int) -> None:
        if ttl_days <= 0:
            await self.clear()
            return
        await asyncio.to_thread(self._prune_file, ttl_days)

    def _prune_file(self, ttl_days: int) -> None:
        if not self.path.exists():
            return
        with closing(self._connect()) as connection:
            self._prune(connection, ttl_days)
            connection.commit()

    async def get_last_sync(self, peer_id: int, topic_id: int = 0) -> int | None:
        """Return the Unix timestamp of the most recent successful page sync."""
        return await asyncio.to_thread(self._get_last_sync, peer_id, topic_id)

    def _get_last_sync(self, peer_id: int, topic_id: int) -> int | None:
        if not self.path.exists():
            return None
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT synced_at FROM history_sync WHERE peer_id = ? AND topic_id = ?",
                (peer_id, topic_id),
            ).fetchone()
        return int(row[0]) if row else None


instrument_class(HistoryCache, include=lambda name: not name.startswith("__"))
