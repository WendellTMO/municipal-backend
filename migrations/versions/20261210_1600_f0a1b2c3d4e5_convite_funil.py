"""convite: quando o PIN foi validado e onde o cadastro foi concluído (funil da demo)

Revision ID: f0a1b2c3d4e5
Revises: e9f0a1b2c3d4
Create Date: 2026-12-10 16:00:00.000000+00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic
revision: str = 'f0a1b2c3d4e5'
down_revision: Union[str, None] = 'e9f0a1b2c3d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.add_column('convite', sa.Column('pin_validado_em', sa.DateTime(timezone=True), nullable=True))
    op.add_column('convite', sa.Column('aceito_canal', sa.String(length=10), nullable=True))


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_column('convite', 'aceito_canal')
    op.drop_column('convite', 'pin_validado_em')
