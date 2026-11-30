import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("services", sa.Column("code", sa.String(253), nullable=True))
    op.create_unique_constraint("uq_services_code", "services", ["code"])
    op.drop_constraint("uq_services_name", "services", type_="unique")
    op.alter_column("services", "name", type_=sa.Text())
    op.add_column("check_results", sa.Column("tls_state", sa.String(16), nullable=True))
    op.add_column(
        "check_results", sa.Column("tls_result_id", sa.BigInteger(), nullable=True)
    )
    op.create_foreign_key(
        "fk_check_results_tls_result_id_check_results",
        "check_results",
        "check_results",
        ["tls_result_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_check_results_tls_result_id_check_results",
        "check_results",
        type_="foreignkey",
    )
    op.drop_column("check_results", "tls_result_id")
    op.drop_column("check_results", "tls_state")
    op.alter_column("services", "name", type_=sa.String(255))
    op.create_unique_constraint("uq_services_name", "services", ["name"])
    op.drop_constraint("uq_services_code", "services", type_="unique")
    op.drop_column("services", "code")
