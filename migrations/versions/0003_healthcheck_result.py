import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("check_results", sa.Column("healthcheck", JSONB(), nullable=True))
    op.add_column(
        "service_statuses", sa.Column("http_level", sa.String(16), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("service_statuses", "http_level")
    op.drop_column("check_results", "healthcheck")
