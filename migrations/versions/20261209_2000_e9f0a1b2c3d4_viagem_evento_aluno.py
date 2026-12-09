"""demo: eventos do aluno na viagem (viu o mapa, compartilhou, avisos já enviados)

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2026-12-09 20:00:00.000000+00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic
revision: str = 'e9f0a1b2c3d4'
down_revision: Union[str, None] = 'd8e9f0a1b2c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.create_table(
        'viagem_evento_aluno',
        sa.Column('viagem_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('aluno_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('tipo', sa.String(length=20), nullable=False),
        sa.Column(
            'criado_em', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False
        ),
        sa.ForeignKeyConstraint(['viagem_id'], ['viagem.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['aluno_id'], ['aluno.usuario_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('viagem_id', 'aluno_id', 'tipo'),
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_table('viagem_evento_aluno')
