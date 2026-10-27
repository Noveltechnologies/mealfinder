"""Listings: the lifecycle and the cap of five active listings per cook."""

from httpx import AsyncClient

from tests.integration.catalog.helpers import (
    CATALOG,
    approved_cook,
    create_listing,
    create_meal,
    listed_meal,
    problem_code,
)
from tests.integration.conftest import SignIn


async def _active_count(client: AsyncClient, cook: dict[str, str]) -> int:
    body = (await client.get(f"{CATALOG}/meals", headers=cook)).json()
    assert body["active_limit"] == 5
    return int(body["active_listings"])


async def _act(client: AsyncClient, cook: dict[str, str], listing_id: str, action: str) -> int:
    response = await client.post(f"{CATALOG}/listings/{listing_id}/{action}", headers=cook)
    return response.status_code


async def test_a_cook_can_have_at_most_five_active_listings(
    client: AsyncClient, sign_in: SignIn
) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    listings = [(await listed_meal(client, cook))[1] for _ in range(5)]
    assert await _active_count(client, cook) == 5

    # A sixth, whether created active or activated later, is refused.
    sixth_meal = await create_meal(client, cook, name="Sixth meal")
    response = await client.post(
        f"{CATALOG}/listings", json={"meal_id": sixth_meal, "activate": True}, headers=cook
    )
    assert response.status_code == 409
    assert problem_code(response) == "active_listing_limit"
    draft = await create_listing(client, cook, sixth_meal)  # drafts don't count
    response = await client.post(f"{CATALOG}/listings/{draft}/activate", headers=cook)
    assert response.status_code == 409
    assert problem_code(response) == "active_listing_limit"

    # Pausing one frees a slot; the paused one can't come back until another goes.
    assert await _act(client, cook, listings[0], "pause") == 200
    assert await _act(client, cook, draft, "activate") == 200
    assert await _act(client, cook, listings[0], "activate") == 409
    assert await _act(client, cook, listings[1], "retire") == 200
    assert await _act(client, cook, listings[0], "activate") == 200
    assert await _active_count(client, cook) == 5


async def test_the_cap_is_per_cook(client: AsyncClient, sign_in: SignIn) -> None:
    first, _ = await approved_cook(client, sign_in, "+919800000001")
    second, _ = await approved_cook(client, sign_in, "+919800000002", "Second Kitchen")
    for _ in range(5):
        await listed_meal(client, first)
    await listed_meal(client, second)
    assert await _active_count(client, second) == 1


async def test_listing_transitions(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id, listing = await listed_meal(client, cook, activate=False)

    assert await _act(client, cook, listing, "pause") == 409  # a draft isn't active
    assert await _act(client, cook, listing, "activate") == 200
    assert await _act(client, cook, listing, "activate") == 200  # already active: no-op
    assert await _act(client, cook, listing, "pause") == 200
    assert await _act(client, cook, listing, "pause") == 409
    assert await _act(client, cook, listing, "retire") == 200
    for action in ("activate", "pause", "retire"):
        response = await client.post(f"{CATALOG}/listings/{listing}/{action}", headers=cook)
        assert response.status_code == 409
        assert problem_code(response) == "invalid_transition"

    # Retired is final, but the meal can be listed afresh.
    await create_listing(client, cook, meal_id, activate=True)


async def test_a_meal_has_one_listing_at_a_time(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id, _ = await listed_meal(client, cook, activate=False)
    response = await client.post(f"{CATALOG}/listings", json={"meal_id": meal_id}, headers=cook)
    assert response.status_code == 409
    assert problem_code(response) == "listing_exists"


async def test_archiving_a_meal_retires_its_listing(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id, listing = await listed_meal(client, cook)

    response = await client.patch(
        f"{CATALOG}/meals/{meal_id}", json={"status": "archived"}, headers=cook
    )
    assert response.status_code == 200
    assert response.json()["listing"] is None
    assert await _active_count(client, cook) == 0
    assert await _act(client, cook, listing, "activate") == 409

    response = await client.post(f"{CATALOG}/listings", json={"meal_id": meal_id}, headers=cook)
    assert response.status_code == 409
    assert problem_code(response) == "meal_archived"

    # Restored, it can be listed again.
    await client.patch(f"{CATALOG}/meals/{meal_id}", json={"status": "active"}, headers=cook)
    await create_listing(client, cook, meal_id, activate=True)
    assert await _active_count(client, cook) == 1


async def test_editing_a_meal_keeps_its_listing(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    meal_id, listing = await listed_meal(client, cook)
    response = await client.patch(
        f"{CATALOG}/meals/{meal_id}",
        json={"name": "Gongura mutton (large)", "price": "299.50", "description": None},
        headers=cook,
    )
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["price"], body["description"]) == (
        "Gongura mutton (large)",
        "299.50",
        None,
    )
    assert body["listing"]["id"] == listing
    assert body["listing"]["status"] == "active"
