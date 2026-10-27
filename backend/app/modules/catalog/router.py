import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.core.db import SessionDep
from app.core.storage import StorageDep
from app.modules.catalog import service
from app.modules.catalog.schemas import (
    CookMealsOut,
    Cuisine,
    Diet,
    ListingCookOut,
    ListingCreate,
    MealCookOut,
    MealCreate,
    MealDetail,
    MealPage,
    MealUpdate,
    PhotoUploadDone,
    PhotoUploadOut,
    PhotoUploadRequest,
)
from app.modules.cooks.service import CurrentCook, RequireApprovedCook

# The cook's own meals and listings. Reading needs a cook profile; changing anything needs
# an approved one. Another cook's meal or listing is a 404, never a 403.
router = APIRouter(prefix="/catalog", tags=["catalog"])

# What customers browse. No sign-in needed.
public_router = APIRouter(prefix="/meals", tags=["meals"])


# --- Meals -------------------------------------------------------------------------------------


@router.get("/meals")
async def list_my_meals(cook: CurrentCook, db: SessionDep, storage: StorageDep) -> CookMealsOut:
    """Your meals, each with its current listing, and how many listings are active."""
    return await service.list_own_meals(db, storage, cook.cook_id)


@router.post("/meals", status_code=status.HTTP_201_CREATED)
async def create_meal(
    body: MealCreate, cook: RequireApprovedCook, db: SessionDep, storage: StorageDep
) -> MealCookOut:
    return await service.create_meal(db, storage, cook.cook_id, body)


@router.get("/meals/{meal_id}")
async def get_my_meal(
    meal_id: uuid.UUID, cook: CurrentCook, db: SessionDep, storage: StorageDep
) -> MealCookOut:
    return await service.get_own_meal(db, storage, cook.cook_id, meal_id)


@router.patch("/meals/{meal_id}")
async def update_meal(
    meal_id: uuid.UUID,
    body: MealUpdate,
    cook: RequireApprovedCook,
    db: SessionDep,
    storage: StorageDep,
) -> MealCookOut:
    """Edit a meal. Setting `status` to `archived` also retires its listing."""
    return await service.update_meal(db, storage, cook.cook_id, meal_id, body)


# --- Photos ------------------------------------------------------------------------------------


@router.post("/meals/{meal_id}/photos/uploads", status_code=status.HTTP_201_CREATED)
async def start_photo_upload(
    meal_id: uuid.UUID,
    body: PhotoUploadRequest,
    cook: RequireApprovedCook,
    db: SessionDep,
    storage: StorageDep,
) -> PhotoUploadOut:
    """Step 1 of adding a photo: a presigned PUT that accepts exactly this one JPEG, PNG or
    WebP file (5 MB max), straight to storage. Then call `POST .../photos` with `upload_id`."""
    return await service.start_photo_upload(
        db, storage, cook.cook_id, meal_id, body.content_type, body.size_bytes
    )


@router.post("/meals/{meal_id}/photos", status_code=status.HTTP_202_ACCEPTED)
async def add_photo(
    meal_id: uuid.UUID,
    body: PhotoUploadDone,
    cook: RequireApprovedCook,
    db: SessionDep,
    storage: StorageDep,
) -> MealCookOut:
    """Step 2: queue the uploaded file for processing. It appears in `pending_photos` until a
    background job has checked it, stripped its metadata and made a thumbnail, then moves to
    `photos`; or stays in `pending_photos` as `failed`, with the reason."""
    return await service.finish_photo_upload(db, storage, cook.cook_id, meal_id, body.upload_id)


@router.delete("/meals/{meal_id}/photos/{photo_id}")
async def delete_photo(
    meal_id: uuid.UUID,
    photo_id: str,
    cook: RequireApprovedCook,
    db: SessionDep,
    storage: StorageDep,
) -> MealCookOut:
    """Remove a photo, or dismiss a pending or failed one (its id is the upload id)."""
    return await service.delete_photo(db, storage, cook.cook_id, meal_id, photo_id)


# --- Listings ----------------------------------------------------------------------------------


@router.post("/listings", status_code=status.HTTP_201_CREATED)
async def create_listing(
    body: ListingCreate, cook: RequireApprovedCook, db: SessionDep
) -> ListingCookOut:
    """List a meal, as a draft or (with `activate`) active at once. A meal has one listing
    at a time, and a cook at most five active ones (409 `active_listing_limit`). A meal with
    a photo still processing can't be activated (409 `photo_processing`)."""
    return await service.create_listing(db, cook.cook_id, body)


@router.post("/listings/{listing_id}/activate")
async def activate_listing(
    listing_id: uuid.UUID, cook: RequireApprovedCook, db: SessionDep
) -> ListingCookOut:
    return await service.activate_listing(db, cook.cook_id, listing_id)


@router.post("/listings/{listing_id}/pause")
async def pause_listing(
    listing_id: uuid.UUID, cook: RequireApprovedCook, db: SessionDep
) -> ListingCookOut:
    return await service.pause_listing(db, cook.cook_id, listing_id)


@router.post("/listings/{listing_id}/retire")
async def retire_listing(
    listing_id: uuid.UUID, cook: RequireApprovedCook, db: SessionDep
) -> ListingCookOut:
    return await service.retire_listing(db, cook.cook_id, listing_id)


# --- Customer browse ---------------------------------------------------------------------------


@public_router.get("")
async def browse_meals(
    db: SessionDep,
    storage: StorageDep,
    cuisine: Cuisine | None = None,
    diet: Annotated[
        Diet | None, Query(description="`veg` also matches vegan and Jain meals")
    ] = None,
    q: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> MealPage:
    """Meals on sale now, city-wide, newest first."""
    return await service.browse(
        db,
        storage,
        cuisine=cuisine,
        diet=diet,
        q=q.strip() if q else None,
        limit=limit,
        offset=offset,
    )


@public_router.get("/{meal_id}")
async def get_meal(meal_id: uuid.UUID, db: SessionDep, storage: StorageDep) -> MealDetail:
    """A meal on sale. Meals that aren't currently listed are a 404."""
    return await service.public_meal(db, storage, meal_id)
