"""Public schemas of the catalog module.

Two audiences, two sets of schemas: cooks manage their own meals (`*CookOut`), customers browse
(`MealCard`, `MealDetail`). Customer schemas carry the cook's display name and nothing else
about the cook, and photo URLs but not storage keys. tests/unit/test_address_leak.py checks
every one of them.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.modules.catalog.models import MAX_ACTIVE_LISTINGS as MAX_ACTIVE_LISTINGS
from app.modules.catalog.models import Allergen as Allergen
from app.modules.catalog.models import Cuisine as Cuisine
from app.modules.catalog.models import Diet as Diet
from app.modules.catalog.models import ListingStatus as ListingStatus
from app.modules.catalog.models import MealStatus as MealStatus
from app.modules.catalog.models import PhotoUploadStatus as PhotoUploadStatus

MealName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Price = Annotated[Decimal, Field(gt=0, le=100_000, max_digits=12, decimal_places=2)]
Allergens = Annotated[list[Allergen], Field(max_length=len(Allergen))]

# Formats the browser may upload; the server re-encodes every photo to WebP regardless.
UploadContentType = Literal["image/jpeg", "image/png", "image/webp"]


# --- Cook-facing -----------------------------------------------------------------------------


class MealCreate(BaseModel):
    name: MealName
    description: Description | None = None
    cuisine: Cuisine
    diet: Diet
    allergens: Allergens = []
    price: Price


class MealUpdate(BaseModel):
    name: MealName | None = None
    description: Description | None = None
    cuisine: Cuisine | None = None
    diet: Diet | None = None
    allergens: Allergens | None = None
    price: Price | None = None
    status: MealStatus | None = None


class PhotoOut(BaseModel):
    id: str
    url: str
    thumb_url: str


class PendingPhotoOut(BaseModel):
    """An uploaded photo that isn't on the meal yet: being processed, or refused."""

    id: uuid.UUID
    status: PhotoUploadStatus
    # For `failed`: too_large, unsupported_type, invalid_image or upload_not_found.
    error: str | None


class ListingCookOut(BaseModel):
    id: uuid.UUID
    meal_id: uuid.UUID
    status: ListingStatus
    created_at: datetime
    activated_at: datetime | None


class MealCookOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    cuisine: Cuisine
    diet: Diet
    allergens: list[Allergen]
    price: Decimal
    status: MealStatus
    photos: list[PhotoOut]
    # Uploads not attached yet. While any is pending, the meal's listing can't be activated.
    pending_photos: list[PendingPhotoOut]
    # The meal's current (not retired) listing, if any.
    listing: ListingCookOut | None
    created_at: datetime
    updated_at: datetime


class CookMealsOut(BaseModel):
    meals: list[MealCookOut]
    active_listings: int
    active_limit: int = MAX_ACTIVE_LISTINGS


class ListingCreate(BaseModel):
    meal_id: uuid.UUID
    # Create the listing active straight away (subject to the cap) instead of as a draft.
    activate: bool = False


class PhotoUploadRequest(BaseModel):
    content_type: UploadContentType
    # The file's exact size. The upload URL accepts only this many bytes.
    size_bytes: Annotated[int, Field(gt=0)]


class PhotoUploadOut(BaseModel):
    """Send the raw file as the body of a `method` request to `url`, with `headers`."""

    upload_id: uuid.UUID
    url: str
    method: Literal["PUT"]
    headers: dict[str, str]
    max_bytes: int
    expires_in: int


class PhotoUploadDone(BaseModel):
    upload_id: uuid.UUID


# --- Customer-facing -------------------------------------------------------------------------


class PublicPhoto(BaseModel):
    url: str
    thumb_url: str


class MealCard(BaseModel):
    """One meal in the customer's list."""

    id: uuid.UUID
    listing_id: uuid.UUID
    name: str
    cuisine: Cuisine
    diet: Diet
    allergens: list[Allergen]
    price: Decimal
    thumb_url: str | None
    cook_name: str


class MealDetail(MealCard):
    description: str | None
    photos: list[PublicPhoto]


class MealPage(BaseModel):
    items: list[MealCard]
    total: int
    limit: int
    offset: int
