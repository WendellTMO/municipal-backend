#!/usr/bin/env bash
# Liga, desliga ou mostra os recursos de cada prefeitura, sem reiniciar a API.
#   recurso.sh                                                  mostra todos
#   recurso.sh "Campina Grande/PB" localizacao_colaborativa off desliga
#   recurso.sh "Campina Grande/PB" dispensar_responsavel on     liga
# Cada processo guarda a leitura por 30 s: a mudança vale em até esse tempo.
set -euo pipefail

BANCO=${BANCO:-buska_db_prod}

# Os valores entram como variáveis do psql, que cuida das aspas (Olho d'Água/PB).
consultar() {
  docker exec -i "$BANCO" sh -c 'psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 "$@"' psql "$@"
}

mostrar() {
  consultar <<'SQL'
select p.nome || '/' || p.estado as prefeitura, r.nome as recurso, r.ligado,
       to_char(r.atualizado_em at time zone 'America/Sao_Paulo', 'DD/MM HH24:MI') as mudou_em
from recurso r join prefeitura p on p.id = r.prefeitura_id order by 1, 2;
SQL
}

if [ $# -eq 0 ]; then
  mostrar
  exit 0
fi

PREFEITURA=$1
NOME=${2:-}
case "${3:-}" in
  on) VALOR=true ;;
  off) VALOR=false ;;
  *) echo "uso: $0 [\"Cidade/UF\" recurso on|off]" >&2; exit 1 ;;
esac
# Um nome errado seria gravado sem efeito nenhum.
case "$NOME" in
  localizacao_colaborativa | dispensar_responsavel | beta_tester | painel_demo) ;;
  *) echo "recurso desconhecido: $NOME" >&2; exit 1 ;;
esac

GRAVADO=$(consultar -At -v "prefeitura=$PREFEITURA" -v "nome=$NOME" -v "valor=$VALOR" <<'SQL'
insert into recurso (prefeitura_id, nome, ligado)
select id, :'nome', :'valor'::boolean from prefeitura where nome || '/' || estado = :'prefeitura'
on conflict (prefeitura_id, nome) do update set ligado = excluded.ligado, atualizado_em = now()
returning nome;
SQL
)
if [ -z "$GRAVADO" ]; then
  echo "prefeitura não encontrada: $PREFEITURA (use o formato Cidade/UF)" >&2
  exit 1
fi
mostrar
