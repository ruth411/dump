"""${message}"""

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    """Apply this forward migration."""
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """Use a new forward migration to correct schema changes."""
    raise RuntimeError("Migrations are forward-only")
