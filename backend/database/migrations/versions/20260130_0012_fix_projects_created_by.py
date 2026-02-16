"""fix missing projects.created_by column

Revision ID: 20260130_0012b
Revises: 20260130_0012
Create Date: 2026-01-30 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "20260130_0012b"
down_revision = "20260130_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if "projects" not in inspector.get_table_names():
        return

    columns = {col["name"] for col in inspector.get_columns("projects")}
    if "created_by" not in columns:
        op.add_column("projects", sa.Column("created_by", sa.Integer(), nullable=True))
        inspector = sa.inspect(bind)
        if "users" in inspector.get_table_names():
            bind.execute(
                sa.text(
                    """
                    UPDATE projects
                    SET created_by = (SELECT MIN(id) FROM users)
                    WHERE created_by IS NULL
                    """
                )
            )
        columns = {col["name"] for col in inspector.get_columns("projects")}
        if "created_by" in columns:
            try:
                op.create_foreign_key(
                    "fk_projects_created_by",
                    "projects",
                    "users",
                    ["created_by"],
                    ["id"],
                    ondelete="CASCADE",
                )
            except Exception:
                pass
            try:
                op.create_index("ix_projects_created_by", "projects", ["created_by"], unique=False)
            except Exception:
                pass


def downgrade() -> None:
    try:
        op.drop_index("ix_projects_created_by", table_name="projects")
    except Exception:
        pass
    try:
        op.drop_constraint("fk_projects_created_by", "projects", type_="foreignkey")
    except Exception:
        pass
    try:
        op.drop_column("projects", "created_by")
    except Exception:
        pass
