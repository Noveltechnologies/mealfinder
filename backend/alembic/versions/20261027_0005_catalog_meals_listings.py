"""catalog meals listings

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "meals",
        sa.Column("cook_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("cuisine", sa.String(length=32), nullable=False),
        sa.Column("diet", sa.String(length=16), nullable=False),
        sa.Column("allergens", postgresql.ARRAY(sa.String(length=32)), nullable=False),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("photo_keys", postgresql.ARRAY(sa.String(length=200)), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "cuisine in ('andhra', 'telangana', 'hyderabadi', 'south_indian', 'north_indian', 'chettinad', 'kerala', 'bengali', 'gujarati', 'indo_chinese', 'continental', 'other')",
            name=op.f("ck_meals_cuisine"),
        ),
        sa.CheckConstraint(
            "diet in ('veg', 'non_veg', 'vegan', 'jain')", name=op.f("ck_meals_diet")
        ),
        sa.CheckConstraint("status in ('active', 'archived')", name=op.f("ck_meals_status")),
        sa.CheckConstraint("price > 0", name=op.f("ck_meals_price_positive")),
        sa.ForeignKeyConstraint(
            ["cook_id"],
            ["cook_profiles.id"],
            name=op.f("fk_meals_cook_id_cook_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meals")),
    )
    op.create_index(op.f("ix_meals_cook_id"), "meals", ["cook_id"], unique=False)
    op.create_table(
        "listings",
        sa.Column("meal_id", sa.Uuid(), nullable=False),
        sa.Column("cook_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status in ('draft', 'active', 'paused', 'retired')", name=op.f("ck_listings_status")
        ),
        sa.ForeignKeyConstraint(
            ["cook_id"],
            ["cook_profiles.id"],
            name=op.f("fk_listings_cook_id_cook_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["meal_id"], ["meals.id"], name=op.f("fk_listings_meal_id_meals"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_listings")),
    )
    op.create_index("ix_listings_cook_id_status", "listings", ["cook_id", "status"], unique=False)
    op.create_index(
        "ix_listings_status_activated_at", "listings", ["status", "activated_at"], unique=False
    )
    op.create_index(
        "uq_listings_live_meal",
        "listings",
        ["meal_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'retired'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_listings_live_meal",
        table_name="listings",
        postgresql_where=sa.text("status <> 'retired'"),
    )
    op.drop_index("ix_listings_status_activated_at", table_name="listings")
    op.drop_index("ix_listings_cook_id_status", table_name="listings")
    op.drop_table("listings")
    op.drop_index(op.f("ix_meals_cook_id"), table_name="meals")
    op.drop_table("meals")
