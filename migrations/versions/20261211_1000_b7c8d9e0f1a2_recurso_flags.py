"""recurso: chaves que ligam e desligam recursos da demo sem reiniciar a API

As duas chaves nascem com o valor que as variáveis de ambiente têm no momento da migração,
então nada muda no meio da troca.

Revision ID: b7c8d9e0f1a2
Revises: f0a1b2c3d4e5
Create Date: 2026-12-11 10:00:00.000000+00:00
"""
import os
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic
revision: str = 'b7c8d9e0f1a2'
down_revision: Union[str, None] = 'f0a1b2c3d4e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# nome da chave, variável de ambiente que ela substitui
CHAVES = [
    ('localizacao_colaborativa', 'LOCALIZACAO_COLABORATIVA'),
    ('dispensar_responsavel', 'DISPENSAR_RESPONSAVEL'),
]


def upgrade() -> None:
    """Upgrade database schema."""
    tabela = op.create_table(
        'recurso',
        sa.Column('nome', sa.String(length=60), primary_key=True),
        sa.Column('ligado', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('atualizado_em', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    linhas = []
    for nome, variavel in CHAVES:
        ligado = os.getenv(variavel, '').lower() in ('1', 'true')
        linhas.append({'nome': nome, 'ligado': ligado})
    op.bulk_insert(tabela, linhas)


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_table('recurso')
