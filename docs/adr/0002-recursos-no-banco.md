# ADR-0002 Chaves de recursos (feature flags) no banco

- **Status:** Accepted
- **Data:** 2026-12-11

## Contexto

A demo depende de dois recursos que precisam ser ligados e desligados com a API no ar:
`localizacao_colaborativa` (alunos compartilham a posição do ônibus), `beta_tester` (botão de
feedback e aviso de beta-tester) e `dispensar_responsavel` (menor entra sem consentimento do
responsável). Eles viviam em variáveis de ambiente. O container só
recebe o ambiente quando é criado, então mudar o valor exigia recriar a API e derrubava quem estava
no meio de uma viagem.

O app também precisa saber se o recurso está ligado para mostrar ou esconder telas.

## Decisão

- Tabela `recurso` (`prefeitura_id`, `nome`, `ligado`, `atualizado_em`).
  Desde 17/12/2026 cada prefeitura tem as suas chaves; antes uma linha valia para todas. Linha ausente vale desligado.
- `recursos_service.ligado(nome, prefeitura_id)` lê a tabela e guarda o resultado por 30 segundos em cada processo
  (API e scheduler). A mudança vale em até 30 segundos.
- Em uma viagem vale a chave da prefeitura da rota (`ligado_na_viagem`), porque o aluno pode ser de
  outra. No consentimento do responsável vale a da prefeitura do aluno.
- Prefeitura nova não tem linha: tudo começa desligado, inclusive `dispensar_responsavel`.
- `GET /v1/recursos` devolve ao app só as chaves que ele usa (hoje `localizacao_colaborativa`).
- O servidor continua sendo a fonte da verdade: com a chave desligada as rotas colaborativas
  respondem 404, mesmo para um app antigo que não conhece a chave.
- Ligar e desligar: `deploy/demo/recurso.sh`, um UPDATE na tabela.
- A migração cria as duas linhas com o valor que as variáveis de ambiente têm na hora, para a troca
  não mudar o comportamento. As variáveis só servem a essa migração.

## Alternativas descartadas

- **Variável de ambiente com reinício:** é o que havia. Derruba a API a cada mudança.
- **Serviço externo (LaunchDarkly, Unleash, Flagsmith):** acrescenta um componente para operar e uma
  dependência de rede para duas chaves.
- **Arquivo de configuração relido pela API:** exige um volume compartilhado entre API e scheduler e
  não tem data da última mudança.

## Consequências

- Uma leitura no banco a cada 30 segundos por processo.
- Sem interface própria: quem opera roda o script. Um interruptor no painel do gestor fica para depois.
- Dois processos podem divergir por até 30 segundos logo após uma mudança.
