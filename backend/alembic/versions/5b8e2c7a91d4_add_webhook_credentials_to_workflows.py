"""add webhook credentials to workflows

Revision ID: 5b8e2c7a91d4
Revises: 0d4f84c43230
Create Date: 2026-12-09 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5b8e2c7a91d4'
down_revision: Union[str, Sequence[str], None] = '0d4f84c43230'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Nullable columns without defaults: existing rows stay valid (both NULL)
    # and PostgreSQL adds them without rewriting the table.
    op.add_column('workflows', sa.Column('webhook_id', sa.String(length=64), nullable=True))
    op.add_column('workflows', sa.Column('webhook_secret_hash', sa.String(length=64), nullable=True))
    op.create_index(op.f('ix_workflows_webhook_id'), 'workflows', ['webhook_id'], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_workflows_webhook_id'), table_name='workflows')
    op.drop_column('workflows', 'webhook_secret_hash')
    op.drop_column('workflows', 'webhook_id')
