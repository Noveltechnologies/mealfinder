"""Catalog's public API: meals, their photos, listings and the customer-facing browse.

Listing lifecycle (anything else is a 409):

    draft  --activate-->  active  --pause-->  paused  --activate-->  active
    draft | active | paused  --retire-->  retired   (final)

A cook may have at most MAX_ACTIVE_LISTINGS active listings. Every path that can raise the
count (create_listing with activate, activate_listing) runs `_lock_and_count_active` first:
it locks the cook's profile row, then the cook's listing rows (SELECT ... FOR UPDATE), and
counts. Concurrent attempts for one cook therefore queue behind each other and each sees the
previous one's result, so the sixth is refused with a 409 instead of slipping through.
A listing also can't be activated while its meal has a photo still being processed.

Photo lifecycle (ADR 0005):

    start_photo_upload   -> a presigned PUT into the private uploads bucket
    finish_photo_upload  -> a pending MealPhotoUpload row, and a job queued on the outbox
    process_photo_upload -> re-verifies and re-encodes the original, writes the media objects,
                            then attaches the key to the meal; or marks the upload failed.
                            Either way it then deletes the original.
"""

import asyncio
import logging
import uuid
from collections.abc import Sequence
from typing import Any, get_args

from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.modules.cooks.service as cooks
from app.core import images
from app.core.db import get_sessionmaker, utcnow
from app.core.errors import ConflictError, NotFoundError, UnprocessableError
from app.core.outbox import enqueue, subscribe
from app.core.storage import ObjectStorage, get_storage
from app.modules.catalog.models import (
    MAX_ACTIVE_LISTINGS,
    VEGETARIAN,
    Allergen,
    Cuisine,
    Diet,
    Listing,
    ListingStatus,
    Meal,
    MealPhotoUpload,
    MealStatus,
    PhotoUploadStatus,
)
from app.modules.catalog.schemas import (
    CookMealsOut,
    ListingCookOut,
    ListingCreate,
    MealCard,
    MealCookOut,
    MealCreate,
    MealDetail,
    MealPage,
    MealUpdate,
    PendingPhotoOut,
    PhotoOut,
    PhotoUploadOut,
    PublicPhoto,
    UploadContentType,
)

log = logging.getLogger(__name__)

MAX_PHOTOS = 5
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
UPLOAD_URL_SECONDS = 600
UPLOAD_TYPES = frozenset(get_args(UploadContentType))

# Outbox topic that runs the re-encode job for one upload.
PHOTO_UPLOADED = "catalog.photo_uploaded"

LIVE = (ListingStatus.DRAFT.value, ListingStatus.ACTIVE.value, ListingStatus.PAUSED.value)


# --- Photo keys --------------------------------------------------------------------------------
# Originals go to the private uploads bucket, keyed by meal so an upload id is bound to its
# meal. Re-encoded photos go to the public media bucket and are named after the upload, so a
# retried job overwrites its own output instead of leaving orphans.


def _upload_key(meal_id: uuid.UUID, upload_id: uuid.UUID) -> str:
    return f"{meal_id}/{upload_id}"


def _photo_key(meal_id: uuid.UUID, photo_id: uuid.UUID) -> str:
    return f"meals/{meal_id}/{photo_id}.webp"


def _thumb_key(photo_key: str) -> str:
    return photo_key.removesuffix(".webp") + "_thumb.webp"


def _photo_id(photo_key: str) -> str:
    return photo_key.rsplit("/", 1)[-1].removesuffix(".webp")


# --- Views -------------------------------------------------------------------------------------


def _photos(storage: ObjectStorage, meal: Meal) -> list[PhotoOut]:
    return [
        PhotoOut(
            id=_photo_id(key),
            url=storage.media.public_url(key),
            thumb_url=storage.media.public_url(_thumb_key(key)),
        )
        for key in meal.photo_keys
    ]


def _pending_view(uploads: Sequence[MealPhotoUpload]) -> list[PendingPhotoOut]:
    return [
        PendingPhotoOut(id=u.id, status=PhotoUploadStatus(u.status), error=u.error) for u in uploads
    ]


def _listing_view(listing: Listing) -> ListingCookOut:
    return ListingCookOut(
        id=listing.id,
        meal_id=listing.meal_id,
        status=ListingStatus(listing.status),
        created_at=listing.created_at,
        activated_at=listing.activated_at,
    )


def _cook_view(
    storage: ObjectStorage,
    meal: Meal,
    listing: Listing | None,
    uploads: Sequence[MealPhotoUpload],
) -> MealCookOut:
    return MealCookOut(
        id=meal.id,
        name=meal.name,
        description=meal.description,
        cuisine=Cuisine(meal.cuisine),
        diet=Diet(meal.diet),
        allergens=[Allergen(a) for a in meal.allergens],
        price=meal.price,
        status=MealStatus(meal.status),
        photos=_photos(storage, meal),
        pending_photos=_pending_view(uploads),
        listing=_listing_view(listing) if listing else None,
        created_at=meal.created_at,
        updated_at=meal.updated_at,
    )


async def _live_listing(db: AsyncSession, meal_id: uuid.UUID) -> Listing | None:
    return await db.scalar(
        select(Listing).where(Listing.meal_id == meal_id, Listing.status.in_(LIVE))
    )


async def _uploads(db: AsyncSession, meal_ids: Sequence[uuid.UUID]) -> list[MealPhotoUpload]:
    """Uploads not attached yet (pending or failed), oldest first."""
    if not meal_ids:
        return []
    return list(
        await db.scalars(
            select(MealPhotoUpload)
            .where(MealPhotoUpload.meal_id.in_(meal_ids))
            .order_by(MealPhotoUpload.created_at, MealPhotoUpload.id)
        )
    )


async def _meal_view(db: AsyncSession, storage: ObjectStorage, meal: Meal) -> MealCookOut:
    await db.flush()
    return _cook_view(
        storage, meal, await _live_listing(db, meal.id), await _uploads(db, [meal.id])
    )


# --- Meals (cook) ------------------------------------------------------------------------------


async def _own_meal(
    db: AsyncSession, cook_id: uuid.UUID, meal_id: uuid.UUID, *, lock: bool = False
) -> Meal:
    stmt = select(Meal).where(Meal.id == meal_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    meal = await db.scalar(stmt)
    # Someone else's meal is indistinguishable from a missing one.
    if meal is None or meal.cook_id != cook_id:
        raise NotFoundError("No such meal")
    return meal


async def create_meal(
    db: AsyncSession, storage: ObjectStorage, cook_id: uuid.UUID, data: MealCreate
) -> MealCookOut:
    meal = Meal(
        cook_id=cook_id,
        name=data.name,
        description=data.description or None,
        cuisine=data.cuisine.value,
        diet=data.diet.value,
        allergens=sorted({a.value for a in data.allergens}),
        price=data.price,
        photo_keys=[],
        status=MealStatus.ACTIVE.value,
    )
    db.add(meal)
    return await _meal_view(db, storage, meal)


async def list_own_meals(
    db: AsyncSession, storage: ObjectStorage, cook_id: uuid.UUID
) -> CookMealsOut:
    meals = list(
        await db.scalars(
            select(Meal).where(Meal.cook_id == cook_id).order_by(Meal.status, Meal.created_at)
        )
    )
    listings = {
        listing.meal_id: listing
        for listing in await db.scalars(
            select(Listing).where(Listing.cook_id == cook_id, Listing.status.in_(LIVE))
        )
    }
    uploads: dict[uuid.UUID, list[MealPhotoUpload]] = {}
    for upload in await _uploads(db, [m.id for m in meals]):
        uploads.setdefault(upload.meal_id, []).append(upload)
    return CookMealsOut(
        meals=[_cook_view(storage, m, listings.get(m.id), uploads.get(m.id, [])) for m in meals],
        active_listings=sum(1 for x in listings.values() if x.status == ListingStatus.ACTIVE),
    )


async def get_own_meal(
    db: AsyncSession, storage: ObjectStorage, cook_id: uuid.UUID, meal_id: uuid.UUID
) -> MealCookOut:
    meal = await _own_meal(db, cook_id, meal_id)
    return await _meal_view(db, storage, meal)


async def update_meal(
    db: AsyncSession,
    storage: ObjectStorage,
    cook_id: uuid.UUID,
    meal_id: uuid.UUID,
    data: MealUpdate,
) -> MealCookOut:
    """Edit a meal. Archiving it also retires its listing; an archived meal can't be sold."""
    meal = await _own_meal(db, cook_id, meal_id, lock=True)
    fields = data.model_fields_set
    if data.name is not None:
        meal.name = data.name
    if "description" in fields:
        meal.description = data.description or None
    if data.cuisine is not None:
        meal.cuisine = data.cuisine.value
    if data.diet is not None:
        meal.diet = data.diet.value
    if data.allergens is not None:
        meal.allergens = sorted({a.value for a in data.allergens})
    if data.price is not None:
        meal.price = data.price
    if data.status is not None and data.status.value != meal.status:
        meal.status = data.status.value
        if data.status == MealStatus.ARCHIVED:
            listing = await _live_listing(db, meal.id)
            if listing is not None:
                listing.status = ListingStatus.RETIRED.value
    return await _meal_view(db, storage, meal)


# --- Photos ------------------------------------------------------------------------------------


def _too_large() -> UnprocessableError:
    return UnprocessableError(
        f"Photos can be at most {MAX_UPLOAD_BYTES // (1024 * 1024)} MB", code="too_large"
    )


async def _check_photo_slot(db: AsyncSession, meal: Meal) -> None:
    """Attached and pending photos both count towards MAX_PHOTOS; failed ones don't."""
    pending = await db.scalar(
        select(func.count())
        .select_from(MealPhotoUpload)
        .where(
            MealPhotoUpload.meal_id == meal.id,
            MealPhotoUpload.status == PhotoUploadStatus.PENDING.value,
        )
    )
    if len(meal.photo_keys) + (pending or 0) >= MAX_PHOTOS:
        raise ConflictError(f"A meal can have at most {MAX_PHOTOS} photos", code="too_many_photos")


async def start_photo_upload(
    db: AsyncSession,
    storage: ObjectStorage,
    cook_id: uuid.UUID,
    meal_id: uuid.UUID,
    content_type: UploadContentType,
    size_bytes: int,
) -> PhotoUploadOut:
    """A presigned PUT for one photo of exactly `size_bytes` bytes of `content_type`.
    Storage refuses anything else; the re-encode job checks both again regardless."""
    meal = await _own_meal(db, cook_id, meal_id)
    if size_bytes > MAX_UPLOAD_BYTES:
        raise _too_large()
    await _check_photo_slot(db, meal)
    upload_id = uuid.uuid4()
    upload = storage.uploads.presign_upload(
        _upload_key(meal.id, upload_id),
        content_type=content_type,
        size=size_bytes,
        expires_in=UPLOAD_URL_SECONDS,
    )
    return PhotoUploadOut(
        upload_id=upload_id,
        url=upload.url,
        method="PUT",
        headers=upload.headers,
        max_bytes=MAX_UPLOAD_BYTES,
        expires_in=UPLOAD_URL_SECONDS,
    )


async def finish_photo_upload(
    db: AsyncSession,
    storage: ObjectStorage,
    cook_id: uuid.UUID,
    meal_id: uuid.UUID,
    upload_id: uuid.UUID,
) -> MealCookOut:
    """Queue an uploaded original for re-encoding. It shows as a pending photo until the job
    attaches it to the meal or refuses it."""
    meal = await _own_meal(db, cook_id, meal_id, lock=True)
    existing = await db.get(MealPhotoUpload, upload_id)
    if existing is not None and existing.meal_id == meal.id:
        raise ConflictError("This upload was already submitted", code="upload_already_submitted")
    await _check_photo_slot(db, meal)
    # Looked up under this meal's prefix only, so another meal's upload id finds nothing.
    if existing is not None or await storage.uploads.info(_upload_key(meal.id, upload_id)) is None:
        raise NotFoundError("No upload with that id for this meal", code="upload_not_found")

    db.add(MealPhotoUpload(id=upload_id, meal_id=meal.id, status=PhotoUploadStatus.PENDING.value))
    enqueue(db, PHOTO_UPLOADED, {"upload_id": str(upload_id)})
    try:
        await db.flush()
    except IntegrityError as exc:  # the same upload submitted twice at once
        raise ConflictError(
            "This upload was already submitted", code="upload_already_submitted"
        ) from exc
    return await _meal_view(db, storage, meal)


class _Refused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


async def _verified_reencode(storage: ObjectStorage, key: str) -> images.EncodedImage:
    """Re-check an original from the untrusted uploads bucket, then re-encode it.

    The presigned PUT should already have enforced the size and type, but nothing in the
    uploads bucket is trusted: a provider that doesn't enforce the signed headers, or a client
    that found another way in, must not get a file past these checks.
    """
    info = await storage.uploads.info(key)
    if info is None:
        raise _Refused("upload_not_found")  # expired, or dismissed
    if info.size > MAX_UPLOAD_BYTES:
        raise _Refused("too_large")
    if info.content_type not in UPLOAD_TYPES:
        raise _Refused("unsupported_type")
    data = await storage.uploads.get(key)
    if len(data) > MAX_UPLOAD_BYTES:  # replaced between the two requests
        raise _Refused("too_large")
    try:
        # Decides the format by sniffing the bytes, not by the stored content type.
        return await asyncio.to_thread(images.reencode, data)
    except images.InvalidImageError as exc:
        raise _Refused("invalid_image") from exc


async def process_photo_upload(
    sessionmaker: async_sessionmaker[AsyncSession], storage: ObjectStorage, upload_id: uuid.UUID
) -> None:
    """The re-encode job for one upload. Safe to run more than once.

    The slow part (download, decode, re-encode, write the media objects) holds no locks. The
    photo is attached only after its media objects exist, in one transaction with the upload
    row's deletion, so a meal never references a missing object. The original is deleted as
    soon as that commits, whatever the outcome; the bucket's expiry rule is only a backstop.
    Storage outages raise, so the outbox retries the job and the photo stays pending.
    """
    async with sessionmaker() as db:
        upload = await db.get(MealPhotoUpload, upload_id)
        if upload is None or upload.status != PhotoUploadStatus.PENDING.value:
            return  # dismissed by the cook, or already done
        meal_id = upload.meal_id
    original = _upload_key(meal_id, upload_id)

    photo_key: str | None = None
    refused: str | None = None
    try:
        encoded = await _verified_reencode(storage, original)
    except _Refused as exc:
        refused = exc.code
    else:
        photo_key = _photo_key(meal_id, upload_id)
        await storage.media.put(photo_key, encoded.full, content_type=images.OUTPUT_CONTENT_TYPE)
        await storage.media.put(
            _thumb_key(photo_key), encoded.thumb, content_type=images.OUTPUT_CONTENT_TYPE
        )

    attached = False
    async with sessionmaker() as db:
        # The same lock order as the cook's requests: the meal, then its uploads.
        meal = await db.scalar(
            select(Meal)
            .where(Meal.id == meal_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        upload = await db.scalar(
            select(MealPhotoUpload)
            .where(MealPhotoUpload.id == upload_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        still_pending = upload is not None and upload.status == PhotoUploadStatus.PENDING.value
        if meal is not None and upload is not None and still_pending:
            if photo_key is not None:
                meal.photo_keys = [*meal.photo_keys, photo_key]
                await db.delete(upload)
                attached = True
            else:
                upload.status = PhotoUploadStatus.FAILED.value
                upload.error = refused
            await db.commit()

    if photo_key is not None and not attached:
        # Dismissed while it was being processed: nothing references these.
        await storage.media.delete(photo_key)
        await storage.media.delete(_thumb_key(photo_key))
    await storage.uploads.delete(original)
    log.info("photo upload %s: %s", upload_id, "attached" if attached else refused or "dismissed")


@subscribe(PHOTO_UPLOADED)
async def _on_photo_uploaded(payload: dict[str, Any]) -> None:
    await process_photo_upload(get_sessionmaker(), get_storage(), uuid.UUID(payload["upload_id"]))


async def delete_photo(
    db: AsyncSession,
    storage: ObjectStorage,
    cook_id: uuid.UUID,
    meal_id: uuid.UUID,
    photo_id: str,
) -> MealCookOut:
    """Remove an attached photo, or dismiss a pending or failed upload."""
    meal = await _own_meal(db, cook_id, meal_id, lock=True)
    key = next((k for k in meal.photo_keys if _photo_id(k) == photo_id), None)
    if key is not None:
        meal.photo_keys = [k for k in meal.photo_keys if k != key]
        view = await _meal_view(db, storage, meal)
        await storage.media.delete(key)
        await storage.media.delete(_thumb_key(key))
        return view

    try:
        upload_id = uuid.UUID(photo_id)
    except ValueError:
        raise NotFoundError("No such photo") from None
    upload = await db.scalar(
        select(MealPhotoUpload)
        .where(MealPhotoUpload.id == upload_id, MealPhotoUpload.meal_id == meal.id)
        .with_for_update()
    )
    if upload is None:
        raise NotFoundError("No such photo")
    await db.delete(upload)
    view = await _meal_view(db, storage, meal)
    await storage.uploads.delete(_upload_key(meal.id, upload_id))
    return view


# --- Listings ----------------------------------------------------------------------------------


async def _lock_and_count_active(db: AsyncSession, cook_id: uuid.UUID) -> int:
    """Take the cook's listing locks (see the module docstring) and count active listings."""
    await cooks.lock_approved_cook(db, cook_id)
    statuses = await db.scalars(
        select(Listing.status)
        .where(Listing.cook_id == cook_id)
        .order_by(Listing.id)
        .with_for_update()
    )
    return sum(1 for status in statuses if status == ListingStatus.ACTIVE.value)


async def _check_no_pending_photos(db: AsyncSession, meal_id: uuid.UUID) -> None:
    pending = await db.scalar(
        select(MealPhotoUpload.id)
        .where(
            MealPhotoUpload.meal_id == meal_id,
            MealPhotoUpload.status == PhotoUploadStatus.PENDING.value,
        )
        .limit(1)
    )
    if pending is not None:
        raise ConflictError(
            "A photo is still being processed. Try again in a moment.", code="photo_processing"
        )


def _check_cap(active: int) -> None:
    if active >= MAX_ACTIVE_LISTINGS:
        raise ConflictError(
            f"You can have at most {MAX_ACTIVE_LISTINGS} active listings. Pause one first.",
            code="active_listing_limit",
        )


async def _own_listing(db: AsyncSession, cook_id: uuid.UUID, listing_id: uuid.UUID) -> Listing:
    listing = await db.scalar(
        select(Listing)
        .where(Listing.id == listing_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if listing is None or listing.cook_id != cook_id:
        raise NotFoundError("No such listing")
    return listing


def _activate(listing: Listing) -> None:
    listing.status = ListingStatus.ACTIVE.value
    listing.activated_at = utcnow()


async def create_listing(
    db: AsyncSession, cook_id: uuid.UUID, data: ListingCreate
) -> ListingCookOut:
    meal = await _own_meal(db, cook_id, data.meal_id)
    active = await _lock_and_count_active(db, cook_id)
    if meal.status != MealStatus.ACTIVE.value:
        raise ConflictError("Archived meals can't be listed", code="meal_archived")
    if await _live_listing(db, meal.id) is not None:
        raise ConflictError("This meal already has a listing", code="listing_exists")
    listing = Listing(meal_id=meal.id, cook_id=cook_id, status=ListingStatus.DRAFT.value)
    if data.activate:
        await _check_no_pending_photos(db, meal.id)
        _check_cap(active)
        _activate(listing)
    db.add(listing)
    try:
        await db.flush()
    except IntegrityError as exc:  # the partial unique index, if a race got past the check
        raise ConflictError("This meal already has a listing", code="listing_exists") from exc
    return _listing_view(listing)


async def activate_listing(
    db: AsyncSession, cook_id: uuid.UUID, listing_id: uuid.UUID
) -> ListingCookOut:
    active = await _lock_and_count_active(db, cook_id)
    listing = await _own_listing(db, cook_id, listing_id)
    if listing.status == ListingStatus.ACTIVE.value:
        return _listing_view(listing)  # already active: nothing to do
    if listing.status not in (ListingStatus.DRAFT.value, ListingStatus.PAUSED.value):
        raise ConflictError(f"Can't activate a {listing.status} listing", code="invalid_transition")
    meal = await _own_meal(db, cook_id, listing.meal_id)
    if meal.status != MealStatus.ACTIVE.value:
        raise ConflictError("Archived meals can't be listed", code="meal_archived")
    await _check_no_pending_photos(db, meal.id)
    _check_cap(active)
    _activate(listing)
    await db.flush()
    return _listing_view(listing)


async def _move(
    db: AsyncSession,
    cook_id: uuid.UUID,
    listing_id: uuid.UUID,
    action: str,
    allowed_from: set[ListingStatus],
    to: ListingStatus,
) -> ListingCookOut:
    listing = await _own_listing(db, cook_id, listing_id)
    if ListingStatus(listing.status) not in allowed_from:
        raise ConflictError(f"Can't {action} a {listing.status} listing", code="invalid_transition")
    listing.status = to.value
    await db.flush()
    return _listing_view(listing)


async def pause_listing(
    db: AsyncSession, cook_id: uuid.UUID, listing_id: uuid.UUID
) -> ListingCookOut:
    return await _move(
        db, cook_id, listing_id, "pause", {ListingStatus.ACTIVE}, ListingStatus.PAUSED
    )


async def retire_listing(
    db: AsyncSession, cook_id: uuid.UUID, listing_id: uuid.UUID
) -> ListingCookOut:
    live = {ListingStatus.DRAFT, ListingStatus.ACTIVE, ListingStatus.PAUSED}
    return await _move(db, cook_id, listing_id, "retire", live, ListingStatus.RETIRED)


# --- Customer browse ---------------------------------------------------------------------------


def _on_sale() -> Select[Meal, uuid.UUID]:
    """Meals customers can see: an active listing, an active meal, an approved cook."""
    return (
        select(Meal, Listing.id)
        .join(Listing, Listing.meal_id == Meal.id)
        .where(
            Listing.status == ListingStatus.ACTIVE.value,
            Meal.status == MealStatus.ACTIVE.value,
            Listing.cook_id.in_(cooks.approved_cook_ids()),
        )
    )


def _card_fields(
    storage: ObjectStorage, meal: Meal, listing_id: uuid.UUID, cook_name: str
) -> dict[str, object]:
    return {
        "id": meal.id,
        "listing_id": listing_id,
        "name": meal.name,
        "cuisine": Cuisine(meal.cuisine),
        "diet": Diet(meal.diet),
        "allergens": [Allergen(a) for a in meal.allergens],
        "price": meal.price,
        "thumb_url": (
            storage.media.public_url(_thumb_key(meal.photo_keys[0])) if meal.photo_keys else None
        ),
        "cook_name": cook_name,
    }


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def browse(
    db: AsyncSession,
    storage: ObjectStorage,
    *,
    cuisine: Cuisine | None = None,
    diet: Diet | None = None,
    q: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> MealPage:
    """Meals on sale city-wide, newest listing first."""
    stmt = _on_sale()
    if cuisine is not None:
        stmt = stmt.where(Meal.cuisine == cuisine.value)
    if diet == Diet.VEG:
        stmt = stmt.where(Meal.diet.in_([d.value for d in VEGETARIAN]))
    elif diet is not None:
        stmt = stmt.where(Meal.diet == diet.value)
    if q:
        pattern = _like(q)
        stmt = stmt.where(
            or_(Meal.name.ilike(pattern, escape="\\"), Meal.description.ilike(pattern, escape="\\"))
        )

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = await db.execute(
        stmt.order_by(Listing.activated_at.desc(), Listing.id).limit(limit).offset(offset)
    )
    page = list(rows)
    names = await cooks.display_names(db, list({meal.cook_id for meal, _ in page}))
    return MealPage(
        items=[
            MealCard.model_validate(_card_fields(storage, meal, listing_id, names[meal.cook_id]))
            for meal, listing_id in page
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


async def public_meal(db: AsyncSession, storage: ObjectStorage, meal_id: uuid.UUID) -> MealDetail:
    row = (await db.execute(_on_sale().where(Meal.id == meal_id))).first()
    if row is None:
        raise NotFoundError("No such meal")
    meal, listing_id = row
    names = await cooks.display_names(db, [meal.cook_id])
    return MealDetail.model_validate(
        {
            **_card_fields(storage, meal, listing_id, names[meal.cook_id]),
            "description": meal.description,
            "photos": [
                PublicPhoto(url=p.url, thumb_url=p.thumb_url) for p in _photos(storage, meal)
            ],
        }
    )
