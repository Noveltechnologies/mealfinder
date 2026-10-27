"""SQLAlchemy models owned by the catalog module.

Other modules reference these rows by id only, never through ORM relationships.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class Cuisine(StrEnum):
    ANDHRA = "andhra"
    TELANGANA = "telangana"
    HYDERABADI = "hyderabadi"
    SOUTH_INDIAN = "south_indian"
    NORTH_INDIAN = "north_indian"
    CHETTINAD = "chettinad"
    KERALA = "kerala"
    BENGALI = "bengali"
    GUJARATI = "gujarati"
    INDO_CHINESE = "indo_chinese"
    CONTINENTAL = "continental"
    OTHER = "other"


class Diet(StrEnum):
    VEG = "veg"
    NON_VEG = "non_veg"
    VEGAN = "vegan"
    JAIN = "jain"


# Diets that count as vegetarian, for the customer's "veg" filter.
VEGETARIAN = (Diet.VEG, Diet.VEGAN, Diet.JAIN)


class Allergen(StrEnum):
    """The allergens FSSAI labelling rules require to be declared."""

    GLUTEN = "gluten"
    CRUSTACEAN = "crustacean"
    EGG = "egg"
    FISH = "fish"
    PEANUT = "peanut"
    SOY = "soy"
    MILK = "milk"
    TREE_NUT = "tree_nut"
    SESAME = "sesame"
    MUSTARD = "mustard"
    SULPHITE = "sulphite"


class MealStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class PhotoUploadStatus(StrEnum):
    PENDING = "pending"  # waiting for the re-encode job
    FAILED = "failed"  # the job refused the file; shown to the cook until dismissed


class ListingStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    RETIRED = "retired"


# The most listings a cook may have active at once.
MAX_ACTIVE_LISTINGS = 5


def _values(enum: type[StrEnum]) -> str:
    return ", ".join(f"'{member.value}'" for member in enum)


def _string_array(length: int) -> ARRAY[str]:
    # varchar[] on Postgres; JSON on the SQLite test fallback, which has no arrays.
    return ARRAY(String(length)).with_variant(JSON(), "sqlite")


class Meal(IdMixin, TimestampMixin, Base):
    __tablename__ = "meals"
    __table_args__ = (
        CheckConstraint("price > 0", name="price_positive"),
        CheckConstraint(f"cuisine in ({_values(Cuisine)})", name="cuisine"),
        CheckConstraint(f"diet in ({_values(Diet)})", name="diet"),
        CheckConstraint(f"status in ({_values(MealStatus)})", name="status"),
    )

    # cook_profiles belongs to cooks, which catalog may depend on.
    cook_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cook_profiles.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(2000))
    cuisine: Mapped[str] = mapped_column(String(32))
    diet: Mapped[str] = mapped_column(String(16))
    allergens: Mapped[list[str]] = mapped_column(_string_array(32), default=list)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    # Media-bucket keys of the re-encoded photos, in display order. Never URLs. A photo is
    # added here only once the re-encode job has written it (see MealPhotoUpload).
    photo_keys: Mapped[list[str]] = mapped_column(_string_array(200), default=list)
    status: Mapped[str] = mapped_column(String(16), default=MealStatus.ACTIVE.value)


class MealPhotoUpload(IdMixin, TimestampMixin, Base):
    """An original the cook uploaded, waiting for (or refused by) the re-encode job.

    The id is the upload id the cook was given. When the job succeeds the row is deleted and
    the photo's key is added to `meals.photo_keys` in the same transaction.
    """

    __tablename__ = "meal_photo_uploads"
    __table_args__ = (CheckConstraint(f"status in ({_values(PhotoUploadStatus)})", name="status"),)

    meal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("meals.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), default=PhotoUploadStatus.PENDING.value)
    # Why the job refused it: an error code from the API's problem types.
    error: Mapped[str | None] = mapped_column(String(32))


class Listing(IdMixin, TimestampMixin, Base):
    """A meal offered for sale. At most five per cook are active (see service.py)."""

    __tablename__ = "listings"
    __table_args__ = (
        CheckConstraint(f"status in ({_values(ListingStatus)})", name="status"),
        # A meal has at most one listing that isn't retired.
        Index(
            "uq_listings_live_meal",
            "meal_id",
            unique=True,
            postgresql_where=text("status <> 'retired'"),
            sqlite_where=text("status <> 'retired'"),
        ),
        Index("ix_listings_cook_id_status", "cook_id", "status"),
        Index("ix_listings_status_activated_at", "status", "activated_at"),
    )

    meal_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("meals.id", ondelete="CASCADE"))
    # Copied from the meal so the five-active cap can lock and count one cook's rows directly.
    cook_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cook_profiles.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), default=ListingStatus.DRAFT.value)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
