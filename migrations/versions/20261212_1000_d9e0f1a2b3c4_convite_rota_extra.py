"""convite: rotas além da principal (o aluno é inscrito em todas ao aceitar)

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-12-12 10:00:00.000000+00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic
revision: str = 'd9e0f1a2b3c4'
down_revision: Union[str, None] = 'c8d9e0f1a2b3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.create_table(
        'convite_rota_extra',
        sa.Column('convite_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('convite.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('rota_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('rota.id', ondelete='CASCADE'), primary_key=True),
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_table('convite_rota_extra')
