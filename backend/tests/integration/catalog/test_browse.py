"""What customers see: active listings of active meals by approved cooks, and nothing else."""

from httpx import AsyncClient

from app.core.auth import Role
from tests.fakes import MemoryStorage
from tests.images import make_image
from tests.integration.catalog.helpers import (
    CATALOG,
    MEALS,
    approved_cook,
    create_listing,
    create_meal,
    listed_meal,
)
from tests.integration.conftest import SignIn

CARD_FIELDS = {
    "id",
    "listing_id",
    "name",
    "cuisine",
    "diet",
    "allergens",
    "price",
    "thumb_url",
    "cook_name",
}


async def _names(client: AsyncClient, **params: str) -> set[str]:
    response = await client.get(MEALS, params=params)
    assert response.status_code == 200, response.text
    return {item["name"] for item in response.json()["items"]}


async def test_only_active_listings_are_public(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    await listed_meal(client, cook, name="Active meal")
    await listed_meal(client, cook, name="Draft meal", activate=False)
    _, paused = await listed_meal(client, cook, name="Paused meal")
    await client.post(f"{CATALOG}/listings/{paused}/pause", headers=cook)
    _, retired = await listed_meal(client, cook, name="Retired meal")
    await client.post(f"{CATALOG}/listings/{retired}/retire", headers=cook)
    archived, _ = await listed_meal(client, cook, name="Archived meal")
    await client.patch(f"{CATALOG}/meals/{archived}", json={"status": "archived"}, headers=cook)
    await create_meal(client, cook, name="Never listed")

    assert await _names(client) == {"Active meal"}
    page = (await client.get(MEALS)).json()
    assert page["total"] == 1

    # Not by id either.
    mine = (await client.get(f"{CATALOG}/meals", headers=cook)).json()["meals"]
    for meal in mine:
        response = await client.get(f"{MEALS}/{meal['id']}")
        expected = 200 if meal["name"] == "Active meal" else 404
        assert response.status_code == expected, meal["name"]


async def test_meals_of_cooks_who_are_no_longer_approved_disappear(
    client: AsyncClient, sign_in: SignIn
) -> None:
    cook, cook_id = await approved_cook(client, sign_in, "+919800000001")
    meal_id, _ = await listed_meal(client, cook)
    assert (await client.get(f"{MEALS}/{meal_id}")).status_code == 200

    admin = await sign_in("+919800000088", Role.ADMIN)
    await client.post(
        f"/api/v1/admin/cooks/{cook_id}/suspend", json={"reason": "Hygiene check"}, headers=admin
    )
    assert await _names(client) == set()
    assert (await client.get(f"{MEALS}/{meal_id}")).status_code == 404

    await client.post(f"/api/v1/admin/cooks/{cook_id}/approve", headers=admin)
    assert (await client.get(f"{MEALS}/{meal_id}")).status_code == 200


async def test_public_meals_show_the_cook_name_and_nothing_else_about_the_cook(
    client: AsyncClient, sign_in: SignIn, storage: MemoryStorage
) -> None:
    cook, cook_id = await approved_cook(client, sign_in, "+919800000001", "Lakshmi's Kitchen")
    meal_id, listing_id = await listed_meal(client, cook)
    started = (
        await client.post(
            f"{CATALOG}/meals/{meal_id}/photos/uploads",
            json={"content_type": "image/jpeg"},
            headers=cook,
        )
    ).json()
    storage.upload(started["fields"]["key"], make_image())
    await client.post(
        f"{CATALOG}/meals/{meal_id}/photos", json={"upload_id": started["upload_id"]}, headers=cook
    )

    [card] = (await client.get(MEALS)).json()["items"]
    assert set(card) == CARD_FIELDS
    assert card["id"] == meal_id
    assert card["listing_id"] == listing_id
    assert card["cook_name"] == "Lakshmi's Kitchen"
    assert card["price"] == "249.00"
    assert card["thumb_url"].startswith(f"https://media.test/meals/{meal_id}/")
    assert card["thumb_url"].endswith("_thumb.webp")

    detail = (await client.get(f"{MEALS}/{meal_id}")).json()
    assert set(detail) == CARD_FIELDS | {"description", "photos"}
    assert detail["description"] == "Slow-cooked mutton with sorrel leaves"
    assert set(detail["photos"][0]) == {"url", "thumb_url"}  # URLs, never storage keys

    # No cook id, phone, user id or address anywhere in what customers get.
    text = (await client.get(MEALS)).text + (await client.get(f"{MEALS}/{meal_id}")).text
    for secret in (cook_id, "+919800000001", "Temple Street", "500001", "17.385"):
        assert secret not in text


async def test_filters(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    for name, cuisine, diet, description in (
        ("Pesarattu", "andhra", "veg", "Green gram dosa with ginger chutney"),
        ("Chicken 65", "hyderabadi", "non_veg", "Fried chicken, curry leaves"),
        ("Avial", "kerala", "vegan", "Mixed vegetables in coconut"),
        ("Dal dhokli", "gujarati", "jain", "No onion, no garlic; 100% homemade"),
    ):
        await listed_meal(
            client, cook, name=name, cuisine=cuisine, diet=diet, description=description
        )

    assert await _names(client, cuisine="kerala") == {"Avial"}
    # "veg" means vegetarian, which vegan and Jain meals are too.
    assert await _names(client, diet="veg") == {"Pesarattu", "Avial", "Dal dhokli"}
    assert await _names(client, diet="vegan") == {"Avial"}
    assert await _names(client, diet="non_veg") == {"Chicken 65"}
    assert await _names(client, q="CHICKEN") == {"Chicken 65"}
    assert await _names(client, q="coconut") == {"Avial"}  # matches the description
    assert await _names(client, q="100%") == {"Dal dhokli"}  # % is literal, not a wildcard
    assert await _names(client, q="%") == {"Dal dhokli"}
    assert await _names(client, q="_") == set()
    assert await _names(client, cuisine="andhra", diet="non_veg") == set()
    assert (await client.get(MEALS, params={"cuisine": "martian"})).status_code == 422
    assert (await client.get(MEALS, params={"diet": "keto"})).status_code == 422


async def test_paging_newest_first(client: AsyncClient, sign_in: SignIn) -> None:
    first, _ = await approved_cook(client, sign_in, "+919800000001")
    second, _ = await approved_cook(client, sign_in, "+919800000002", "Second Kitchen")
    for i in range(3):
        await listed_meal(client, first, name=f"First {i}")
    meal_id = await create_meal(client, second, name="Newest")
    await create_listing(client, second, meal_id, activate=True)

    page = (await client.get(MEALS, params={"limit": "2"})).json()
    assert (page["total"], page["limit"], page["offset"]) == (4, 2, 0)
    assert [item["name"] for item in page["items"]] == ["Newest", "First 2"]
    assert page["items"][0]["cook_name"] == "Second Kitchen"
    rest = (await client.get(MEALS, params={"limit": "2", "offset": "2"})).json()["items"]
    assert [item["name"] for item in rest] == ["First 1", "First 0"]
    assert (await client.get(MEALS, params={"limit": "51"})).status_code == 422
