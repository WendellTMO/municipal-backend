"""recurso: cada prefeitura tem as suas chaves

As prefeituras que já têm gente cadastrada ficam com os valores de hoje. As demais ficam sem
linha, que vale desligado: prefeitura nova começa exigindo o consentimento do responsável.

Revision ID: c3e4f5a6b7d8
Revises: b2d3f4a5c6e7
Create Date: 2026-12-17 15:00:00.000000+00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic
revision: str = 'c3e4f5a6b7d8'
down_revision: Union[str, None] = 'b2d3f4a5c6e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUNAS = [
    sa.Column('nome', sa.String(length=60), primary_key=True),
    sa.Column('ligado', sa.Boolean(), nullable=False, server_default=sa.false()),
    sa.Column('atualizado_em', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
]


def _colunas() -> list[sa.Column]:
    copias = []
    for coluna in COLUNAS:
        copias.append(coluna.copy())
    return copias


def upgrade() -> None:
    """Upgrade database schema."""
    op.execute('ALTER TABLE recurso RENAME TO recurso_antigo')
    op.execute('ALTER INDEX recurso_pkey RENAME TO recurso_antigo_pkey')
    op.create_table(
        'recurso',
        sa.Column(
            'prefeitura_id', postgresql.UUID(as_uuid=True),
            sa.ForeignKey('prefeitura.id', ondelete='CASCADE'), primary_key=True,
        ),
        *_colunas(),
    )
    op.execute(
        'INSERT INTO recurso (prefeitura_id, nome, ligado, atualizado_em) '
        'SELECT p.prefeitura_id, r.nome, r.ligado, r.atualizado_em '
        'FROM recurso_antigo r '
        'CROSS JOIN (SELECT DISTINCT prefeitura_id FROM usuario WHERE prefeitura_id IS NOT NULL) p'
    )
    op.drop_table('recurso_antigo')


def downgrade() -> None:
    """Downgrade database schema."""
    op.execute('ALTER TABLE recurso RENAME TO recurso_novo')
    op.execute('ALTER INDEX recurso_pkey RENAME TO recurso_novo_pkey')
    op.create_table('recurso', *_colunas())
    # Uma chave só para todas: fica ligada apenas se nenhuma prefeitura a desligou.
    op.execute(
        'INSERT INTO recurso (nome, ligado, atualizado_em) '
        'SELECT nome, bool_and(ligado), max(atualizado_em) FROM recurso_novo GROUP BY nome'
    )
    op.drop_table('recurso_novo')
