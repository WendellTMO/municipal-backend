#!/usr/bin/env bash
# Funil dos convites da demo, direto do banco de produção. Rode na VM:
#
#   deploy/demo/relatorio-funil.sh
#
# Só lê. A seção 3 lista nome e e-mail de quem parou em alguma etapa: a saída é só para o gestor.
set -euo pipefail
CONTAINER=${CONTAINER:-buska_db_prod}
docker exec -i "$CONTAINER" sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -P pager=off" < "$(dirname "${BASH_SOURCE[0]}")/relatorio-funil.sql"
