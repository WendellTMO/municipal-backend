#!/usr/bin/env bash
# Liga, desliga ou mostra as chaves de recursos da demo, sem reiniciar a API.
#   recurso.sh                              mostra todas
#   recurso.sh localizacao_colaborativa off desliga
#   recurso.sh dispensar_responsavel on     liga
# Cada processo guarda a leitura por 30 s: a mudança vale em até esse tempo.
set -euo pipefail

PSQL='docker exec -i buska_db_prod sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -v ON_ERROR_STOP=1"'

if [ $# -eq 0 ]; then
  echo "select nome, ligado, to_char(atualizado_em at time zone 'America/Sao_Paulo', 'DD/MM HH24:MI') as mudou_em from recurso order by nome;" | eval "$PSQL"
  exit 0
fi

NOME=$1
case "${2:-}" in
  on) VALOR=true ;;
  off) VALOR=false ;;
  *) echo "uso: $0 [nome on|off]" >&2; exit 1 ;;
esac
# Só letras minúsculas e sublinhado: o nome vai para dentro do SQL.
case "$NOME" in
  *[!a-z_]*) echo "nome inválido: $NOME" >&2; exit 1 ;;
esac

echo "insert into recurso (nome, ligado) values ('$NOME', $VALOR) on conflict (nome) do update set ligado = $VALOR, atualizado_em = now(); select nome, ligado from recurso order by nome;" | eval "$PSQL"
