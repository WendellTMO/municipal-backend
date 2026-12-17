# Deploy da demo

## Gerar e publicar o APK

Na VM, como o usuário do runner do front:

```bash
deploy/demo/build-apk-demo.sh                 # só gera ~/buska-demo.apk
PUBLICAR=1 NOTAS="Mapa mais rápido|Correção no login" deploy/demo/build-apk-demo.sh
```

No seu computador (o site web), sem usar o `.env` do seu clone:

```bash
deploy/demo/publicar-web-demo.sh
```

`deploy/demo/verificar-demo.sh` confere o que está no ar (páginas, API, login, bundle sem localhost, hash do APK) e sai com erro se algo falhar. Os dois scripts acima já o rodam no fim.

## Simular o ônibus (para mostrar a demo)

Cria o horário de agora e a viagem de hoje, inicia como motorista e move o ônibus pelas ruas
entre os pontos da rota. Quem estiver confirmado na rota vê o ônibus na tela de localização.

```bash
python3 deploy/demo/simular-viagem.py                      # 5 minutos, viagem segue em andamento
python3 deploy/demo/simular-viagem.py --duracao 600 --finalizar
```

Opções: `--rota`, `--sentido`, `--duracao`, `--passo`, `--url`, `--gestor`, `--motorista`, `--senha`.
Se já houver uma viagem em andamento na rota, ela é reaproveitada.

Variáveis (todas opcionais):

| Variável | Padrão |
|---|---|
| `BRANCH` | `demo` |
| `API_URL` | `https://buska.lsd.ufcg.edu.br` |
| `MIN_VERSION_CODE` | `0` |
| `NOTAS` | assuntos dos 5 últimos commits do front, ou "Melhorias e correções" |
| `PUBLICAR` | `0` |

O versionCode é `minutos desde 1970` e chega ao gradle em `BUSKA_VERSION_CODE`.
O versionName vem do `version` do `package.json` do front, sem alteração (ele já inclui o sufixo, por exemplo `1.0.4-beta`).
Com `PUBLICAR=1` o script aborta se a assinatura não passar no `apksigner` ou se o
versionCode não for maior que o de `app-version.json` já publicado.

A publicação em `/var/www/buska-app` segue esta ordem: `buska-anterior.apk`,
`buska.apk` e por último `app-version.json` (escrita atômica via `mv`).

Faça backup de `~/buska-demo-release.keystore` e `~/buska-demo-keystore.pass`.
Sem a mesma chave ninguém consegue atualizar o app por cima.

## Ligar e desligar recursos de uma prefeitura

As chaves ficam na tabela `recurso`, uma linha por prefeitura e recurso. Sem linha, vale desligado:
prefeitura nova começa com tudo desligado. Não precisa reiniciar a API: a mudança vale em até 30 segundos.

```bash
bash deploy/demo/recurso.sh                                                  # mostra todas
bash deploy/demo/recurso.sh "Campina Grande/PB" localizacao_colaborativa off # desliga
bash deploy/demo/recurso.sh "Campina Grande/PB" localizacao_colaborativa on  # liga
```

- `localizacao_colaborativa`: alunos compartilham a posição do ônibus. Desligada, o app esconde os
  botões e o servidor recusa os envios.
- `beta_tester`: botão amarelo de feedback e aviso de beta-tester. Desligada, o app esconde os dois.
- `dispensar_responsavel`: menor entra sem consentimento do responsável. Só para a prefeitura da demo.
- `painel_demo`: painel de acompanhamento em `/painel`, só para o e-mail de `PAINEL_EMAIL`.

## app-version.json

```json
{
  "versionCode": 29000000,
  "versionName": "1.2.0-beta",
  "apkUrl": "https://buska.lsd.ufcg.edu.br/buska.apk",
  "sha256": "<hash do apk>",
  "notas": ["Mapa mais rápido", "Correção no login"],
  "minVersionCode": 0,
  "publicadoEm": "2026-10-28T12:00:05Z"
}
```

`minVersionCode` força a atualização: apps instalados com versionCode menor que ele
devem bloquear o uso até atualizar. Com `0` a atualização é opcional.

## nginx

`nginx-demo.conf` serve `/app-version.json` e `/buska.apk` com `Cache-Control: no-cache`, antes do
`location /`, para o app sempre ver a versão publicada mais recente.

`/termos-de-uso` e `/politica-de-privacidade` devolvem `termos-de-uso.html` e
`politica-de-privacidade.html`, páginas só com o texto dos Termos de Serviço e da Política de
Privacidade. Os arquivos são publicados por `publicar-web-demo.sh` junto com o site, e os dois
`location =` do `nginx-demo.conf` precisam estar ativos no nginx da VM. Ao mudar os dados que o app
coleta ou as regras de uso, atualize o texto, a versão e o Anexo I (histórico) do documento afetado,
e a constante `TERMOS_DE_USO_VERSAO` em `app/services/convite_service.py`.

## Backup

`backup-diario.sh` roda todo dia às 03:00 pelo cron do usuário `ubuntu` da VM (`crontab -l` mostra) e
grava `~/backups/diario-*.dump`, mantendo 7. O log fica em `~/backup-diario.log`. Para restaurar:
`docker exec -i buska_db_prod pg_restore -U "$POSTGRES_USER" -d NOVO_BANCO --no-owner < arquivo.dump`
(teste num banco novo antes de mexer no de produção).

Os backups e a chave do APK (`~/buska-demo-release.keystore` e `~/buska-demo-keystore.pass`) ficam só na
VM. `baixar-backups.sh`, rodado no seu computador, copia o dump mais recente e a chave para
`~/buska-backups`. Sem a chave ninguém atualiza o app por cima de uma versão instalada.

