import sqlite3

import pytest

from linuxgram.core.history_cache import HistoryCache


@pytest.mark.asyncio
async def test_history_cache_stores_and_reads_pages(tmp_path):
    cache = HistoryCache(tmp_path / "history.sqlite3")
    await cache.store_page(
        peer_id=-100123,
        topic_id=0,
        records=[
            (10, 1000, b"ten"),
            (12, 1200, b"twelve"),
            (11, 1100, b"eleven"),
        ],
        ttl_days=7,
    )

    assert await cache.get_page(-100123, 0, 2, ttl_days=7) == [b"twelve", b"eleven"]
    assert await cache.get_page(-100123, 0, 2, offset_id=12, ttl_days=7) == [b"eleven", b"ten"]


@pytest.mark.asyncio
async def test_history_cache_separates_chats_and_topics(tmp_path):
    cache = HistoryCache(tmp_path / "history.sqlite3")
    await cache.store_page(100, 0, [(1, 1, b"chat")], ttl_days=7)
    await cache.store_page(100, 55, [(2, 2, b"topic")], ttl_days=7)

    assert await cache.get_page(100, 0, 10, ttl_days=7) == [b"chat"]
    assert await cache.get_page(100, 55, 10, ttl_days=7) == [b"topic"]


@pytest.mark.asyncio
async def test_history_cache_reconciles_deleted_messages_in_fetched_range(tmp_path):
    path = tmp_path / "history.sqlite3"
    cache = HistoryCache(path)
    await cache.store_page(
        100, 0, [(10, 1, b"ten"), (11, 2, b"deleted"), (12, 3, b"twelve")], ttl_days=7
    )
    await cache.store_page(100, 0, [(10, 1, b"ten-new"), (12, 3, b"twelve")], ttl_days=7)

    assert await cache.get_page(100, 0, 10, ttl_days=7) == [b"twelve", b"ten-new"]


@pytest.mark.asyncio
async def test_zero_retention_disables_and_clears_history_cache(tmp_path):
    path = tmp_path / "history.sqlite3"
    cache = HistoryCache(path)
    await cache.store_page(100, 0, [(1, 1, b"message")], ttl_days=7)
    await cache.store_page(100, 0, [(2, 2, b"ignored")], ttl_days=0)

    assert await cache.get_page(100, 0, 10, ttl_days=7) == []
    with sqlite3.connect(path) as connection:
        count = connection.execute("SELECT COUNT(*) FROM history_messages").fetchone()[0]
    assert count == 0


@pytest.mark.asyncio
async def test_history_cache_file_is_private(tmp_path):
    path = tmp_path / "history.sqlite3"
    cache = HistoryCache(path)
    await cache.store_page(100, 0, [(1, 1, b"message")], ttl_days=7)

    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700



@pytest.mark.asyncio
async def test_history_cache_records_last_successful_sync(tmp_path):
    cache = HistoryCache(tmp_path / "history.sqlite3")
    await cache.store_page(100, 55, [(1, 1, b"topic message")], ttl_days=7)

    synced_at = await cache.get_last_sync(100, 55)

    assert synced_at is not None
    assert synced_at > 0
