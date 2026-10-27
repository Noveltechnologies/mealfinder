"""Only approved cooks change the catalog; cooks only ever see their own meals.

The 403s come from the approved-cook dependency (the sentinel test proves the routes run it),
and someone else's meal or listing is a 404, so ids can't be probed.
"""

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.auth import Role
from app.core.errors import AppError
from app.modules.cooks import service as cooks
from tests.integration.catalog.helpers import (
    CATALOG,
    MEAL,
    approved_cook,
    create_meal,
    listed_meal,
    problem_code,
)
from tests.integration.conftest import SignIn
from tests.integration.cooks.helpers import add_address, apply, decide

ADMIN_PHONE = "+919800000099"
MEAL_ID_PLACEHOLDER = "00000000-0000-0000-0000-000000000000"


async def _create(client: AsyncClient, headers: dict[str, str]) -> tuple[int, str]:
    response = await client.post(f"{CATALOG}/meals", json=MEAL, headers=headers)
    return response.status_code, problem_code(response) if response.status_code >= 400 else ""


async def test_only_approved_cooks_create_meals(client: AsyncClient, sign_in: SignIn) -> None:
    admin = await sign_in(ADMIN_PHONE, Role.ADMIN)
    assert (await client.post(f"{CATALOG}/meals", json=MEAL)).status_code == 401
    assert await _create(client, await sign_in("+919800000003")) == (403, "cook_not_approved")
    assert await _create(client, admin) == (403, "cook_not_approved")

    cook = await sign_in("+919800000001")
    cook_id = await apply(client, cook)
    assert await _create(client, cook) == (403, "cook_not_approved")  # pending

    await decide(client, admin, cook_id, "reject", "Missing details")
    assert await _create(client, cook) == (403, "cook_not_approved")  # rejected

    await client.post("/api/v1/cooks/me/resubmit", headers=cook)
    await add_address(client, cook)
    await decide(client, admin, cook_id, "approve")
    assert await _create(client, cook) == (201, "")
    meal_id = (await client.get(f"{CATALOG}/meals", headers=cook)).json()["meals"][0]["id"]

    await decide(client, admin, cook_id, "suspend", "Complaint under review")
    assert await _create(client, cook) == (403, "cook_not_approved")  # suspended
    # A suspended cook can still see their meals, but not change them or their listings.
    listing = await client.post(f"{CATALOG}/listings", json={"meal_id": meal_id}, headers=cook)
    assert listing.status_code == 403
    mine = await client.get(f"{CATALOG}/meals", headers=cook)
    assert mine.status_code == 200
    assert len(mine.json()["meals"]) == 1


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/meals"),
        ("PATCH", f"/meals/{MEAL_ID_PLACEHOLDER}"),
        ("POST", f"/meals/{MEAL_ID_PLACEHOLDER}/photos/uploads"),
        ("POST", f"/meals/{MEAL_ID_PLACEHOLDER}/photos"),
        ("DELETE", f"/meals/{MEAL_ID_PLACEHOLDER}/photos/x"),
        ("POST", "/listings"),
        ("POST", f"/listings/{MEAL_ID_PLACEHOLDER}/activate"),
        ("POST", f"/listings/{MEAL_ID_PLACEHOLDER}/pause"),
        ("POST", f"/listings/{MEAL_ID_PLACEHOLDER}/retire"),
    ],
)
async def test_every_catalog_write_runs_the_approved_cook_dependency(
    app: FastAPI, client: AsyncClient, method: str, path: str
) -> None:
    # Swap the dependency for one that always refuses: a route that didn't use it would
    # answer 401 (no token) instead of this.
    class Sentinel(AppError):
        status_code = 418
        code = "sentinel"

    async def refuse() -> None:
        raise Sentinel("dependency ran")

    app.dependency_overrides[cooks.require_approved_cook.dependency] = refuse
    response = await client.request(method, f"{CATALOG}{path}", json={})
    assert response.status_code == 418, response.text


async def test_another_cooks_meal_or_listing_is_not_found(
    client: AsyncClient, sign_in: SignIn
) -> None:
    owner, _ = await approved_cook(client, sign_in, "+919800000001")
    other, _ = await approved_cook(client, sign_in, "+919800000002", "Other Kitchen")
    meal_id, listing_id = await listed_meal(client, owner, activate=False)

    attempts = [
        ("GET", f"/meals/{meal_id}", None),
        ("PATCH", f"/meals/{meal_id}", {"name": "Hijacked"}),
        ("PATCH", f"/meals/{meal_id}", {"status": "archived"}),
        (
            "POST",
            f"/meals/{meal_id}/photos/uploads",
            {"content_type": "image/png", "size_bytes": 100},
        ),
        ("POST", f"/meals/{meal_id}/photos", {"upload_id": MEAL_ID_PLACEHOLDER}),
        ("POST", "/listings", {"meal_id": meal_id}),
        ("POST", f"/listings/{listing_id}/activate", None),
        ("POST", f"/listings/{listing_id}/pause", None),
        ("POST", f"/listings/{listing_id}/retire", None),
    ]
    for method, path, body in attempts:
        response = await client.request(method, f"{CATALOG}{path}", json=body, headers=other)
        assert response.status_code == 404, (method, path, response.text)
        assert problem_code(response) == "not_found"

    # Nothing changed for the owner.
    mine = (await client.get(f"{CATALOG}/meals", headers=owner)).json()
    assert [m["name"] for m in mine["meals"]] == [MEAL["name"]]
    assert mine["meals"][0]["listing"]["status"] == "draft"
    assert (await client.get(f"{CATALOG}/meals", headers=other)).json()["meals"] == []


async def test_reading_meals_needs_a_cook_profile(client: AsyncClient, sign_in: SignIn) -> None:
    customer = await sign_in("+919800000003")
    response = await client.get(f"{CATALOG}/meals", headers=customer)
    assert response.status_code == 403
    assert problem_code(response) == "no_cook_profile"


async def test_create_meal_validates_its_fields(client: AsyncClient, sign_in: SignIn) -> None:
    cook, _ = await approved_cook(client, sign_in, "+919800000001")
    for bad in (
        {"price": "0"},
        {"price": "-5"},
        {"price": "12.345"},
        {"cuisine": "martian"},
        {"diet": "pescatarian"},
        {"allergens": ["gluten", "kryptonite"]},
        {"name": "x"},
    ):
        response = await client.post(f"{CATALOG}/meals", json={**MEAL, **bad}, headers=cook)
        assert response.status_code == 422, bad

    meal_id = await create_meal(client, cook, allergens=["sesame", "gluten", "sesame"])
    meal = (await client.get(f"{CATALOG}/meals/{meal_id}", headers=cook)).json()
    assert meal["allergens"] == ["gluten", "sesame"]
    assert meal["price"] == "249.00"
