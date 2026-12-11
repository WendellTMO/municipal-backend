"""recurso: chave beta_tester (botão de feedback e aviso de beta-tester da demo)

Nasce ligada: hoje todo usuário vê o botão e o aviso, e a troca não deve mudar isso.

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-11 15:00:00.000000+00:00
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic
revision: str = 'c8d9e0f1a2b3'
down_revision: Union[str, None] = 'b7c8d9e0f1a2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.execute("INSERT INTO recurso (nome, ligado) VALUES ('beta_tester', true) ON CONFLICT (nome) DO NOTHING")


def downgrade() -> None:
    """Downgrade database schema."""
    op.execute("DELETE FROM recurso WHERE nome = 'beta_tester'")
