"""The five-active cap holds under concurrent requests (Postgres only: it relies on row locks).

Each request runs in its own session and connection, so they really race in the database. To
make the race certain rather than lucky, `_all_at_once` holds the listings table locked until
every request is blocked inside the database, then lets them all go at the same moment.
Without the service's locking, every request would then count the same active listings and
all of them would succeed (this was checked by running these tests with the locks removed).
"""

import asyncio
from collections import Counter
from collections.abc import Awaitable

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.catalog.helpers import CATALOG, approved_cook, create_meal, listed_meal
from tests.integration.conftest import SignIn


@pytest.fixture(autouse=True)
def _postgres_only(on_postgres: bool) -> None:
    if not on_postgres:
        pytest.skip("needs Postgres row locks (set MF_TEST_DATABASE_URL)")


async def _all_at_once(engine: AsyncEngine, requests: list[Awaitable[Response]]) -> list[Response]:
    async with engine.connect() as gate:
        await gate.execute(text("LOCK TABLE listings IN ACCESS EXCLUSIVE MODE"))
        pending = asyncio.gather(*requests)
        for _ in range(500):
            # Activity stats are snapshotted per transaction; take a fresh look each time.
            await gate.execute(text("select pg_stat_clear_snapshot()"))
            waiting = await gate.scalar(
                text(
                    "select count(*) from pg_stat_activity "
                    "where datname = current_database() and wait_event_type = 'Lock'"
                )
            )
            if waiting == len(requests):
                break
            await asyncio.sleep(0.02)
        else:
            raise AssertionError(f"only {waiting} of {len(requests)} requests reached the gate")
        await gate.rollback()  # releases the table lock: everyone goes at once
    return await pending


async def _active_count(client: AsyncClient, cook: dict[str, str]) -> int:
    return int((await client.get(f"{CATALOG}/meals", headers=cook)).json()["active_listings"])


async def test_ten_parallel_activations_with_four_active_let_exactly_one_through(
    client: AsyncClient, sign_in: SignIn, engine: AsyncEngine
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    for _ in range(4):
        await listed_meal(client, cook)
    drafts = [(await listed_meal(client, cook, activate=False))[1] for _ in range(10)]
    assert await _active_count(client, cook) == 4

    responses = await _all_at_once(
        engine, [client.post(f"{CATALOG}/listings/{d}/activate", headers=cook) for d in drafts]
    )

    assert Counter(r.status_code for r in responses) == {200: 1, 409: 9}
    assert all(
        r.json()["type"].endswith("/active_listing_limit")
        for r in responses
        if r.status_code == 409
    )
    assert await _active_count(client, cook) == 5


async def test_parallel_creates_from_zero_stop_at_five(
    client: AsyncClient, sign_in: SignIn, engine: AsyncEngine
) -> None:
    # With no listings yet there are no listing rows to lock: the cook-row lock is what
    # serializes these.
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meals = [await create_meal(client, cook, name=f"Meal {i}") for i in range(10)]

    responses = await _all_at_once(
        engine,
        [
            client.post(f"{CATALOG}/listings", json={"meal_id": m, "activate": True}, headers=cook)
            for m in meals
        ],
    )

    assert Counter(r.status_code for r in responses) == {201: 5, 409: 5}
    assert await _active_count(client, cook) == 5
