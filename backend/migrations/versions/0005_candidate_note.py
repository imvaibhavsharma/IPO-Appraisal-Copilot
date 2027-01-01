"""field candidate note: a total added up from its printed parts, a line printed under another name

Revision ID: 0005
Revises: 0004
Create Date: 2027-01-01 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0005'
down_revision: str | None = '0004'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('field_candidates', schema=None) as batch_op:
        batch_op.add_column(sa.Column('note', sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('field_candidates', schema=None) as batch_op:
        batch_op.drop_column('note')
