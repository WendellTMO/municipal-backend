-- Funil dos convites da demo: do e-mail enviado até o uso do app. Rodado por relatorio-funil.sh.
-- A seção 3 lista nome e e-mail de quem parou: só para o gestor, não compartilhe a saída.

\echo '== 1. Funil (cada etapa conta quem chegou nela; % sobre os convidados)'
WITH c AS (
    SELECT * FROM convite WHERE status <> 'CANCELADO'
),
etapas AS (
    SELECT
        c.id,
        c.enviado_em IS NOT NULL AS enviado,
        c.pin_validado_em IS NOT NULL AS abriu,
        c.status = 'ACEITO' AS cadastrou,
        c.aceito_canal,
        EXISTS (
            SELECT 1 FROM evento_telemetria t
            WHERE t.usuario_id = c.aluno_id AND t.plataforma IN ('android', 'ios')
        ) AS usou_app,
        EXISTS (
            SELECT 1 FROM evento_telemetria t
            WHERE t.usuario_id = c.aluno_id AND t.plataforma = 'web'
        ) AS usou_site,
        EXISTS (
            SELECT 1 FROM alunos_confirmados a
            WHERE a.aluno_id = c.aluno_id AND a.confirmacao
        ) AS confirmou,
        EXISTS (
            SELECT 1 FROM viagem_evento_aluno e
            WHERE e.aluno_id = c.aluno_id AND e.tipo = 'viu_mapa'
        ) AS viu_mapa,
        EXISTS (
            SELECT 1 FROM viagem_evento_aluno e
            WHERE e.aluno_id = c.aluno_id AND e.tipo = 'compartilhou'
        ) AS compartilhou
    FROM c
),
total AS (SELECT count(*) AS n FROM etapas)
SELECT etapa, alunos, round(100.0 * alunos / nullif((SELECT n FROM total), 0)) AS pct
FROM (
    VALUES
        (1, 'Convidados', (SELECT count(*) FROM etapas)),
        (2, 'E-mail do convite enviado', (SELECT count(*) FROM etapas WHERE enviado)),
        (3, 'Abriram e acertaram o PIN', (SELECT count(*) FROM etapas WHERE abriu)),
        (4, 'Concluíram o cadastro', (SELECT count(*) FROM etapas WHERE cadastrou)),
        (5, '   ... pelo site', (SELECT count(*) FROM etapas WHERE aceito_canal = 'site')),
        (6, '   ... pelo app', (SELECT count(*) FROM etapas WHERE aceito_canal = 'app')),
        (7, 'Usaram o app (Android)', (SELECT count(*) FROM etapas WHERE usou_app)),
        (8, 'Usaram o site', (SELECT count(*) FROM etapas WHERE usou_site)),
        (9, 'Confirmaram presença em alguma viagem', (SELECT count(*) FROM etapas WHERE confirmou)),
        (10, 'Viram o ônibus no mapa', (SELECT count(*) FROM etapas WHERE viu_mapa)),
        (11, 'Compartilharam a localização', (SELECT count(*) FROM etapas WHERE compartilhou))
) AS f(ordem, etapa, alunos)
ORDER BY ordem;

\echo '== 2. Tempo entre as etapas (mediana, em horas)'
SELECT
    round((percentile_cont(0.5) WITHIN GROUP (
        ORDER BY extract(epoch FROM pin_validado_em - enviado_em)) / 3600)::numeric, 1
    ) AS envio_ate_pin,
    round((percentile_cont(0.5) WITHIN GROUP (
        ORDER BY extract(epoch FROM aceito_em - pin_validado_em)) / 3600)::numeric, 1
    ) AS pin_ate_cadastro,
    round((percentile_cont(0.5) WITHIN GROUP (
        ORDER BY extract(epoch FROM aceito_em - enviado_em)) / 3600)::numeric, 1
    ) AS envio_ate_cadastro
FROM convite
WHERE status <> 'CANCELADO';

\echo '== 3. Quem parou em cada etapa (para lembrete só a quem precisa)'
SELECT
    CASE
        WHEN c.status = 'PENDENTE' THEN '1. convite ainda na fila'
        WHEN c.status = 'EXPIRADO' THEN '2. convite expirou sem cadastro'
        WHEN c.status = 'ENVIADO' AND c.pin_validado_em IS NULL THEN '3. não abriu o convite'
        WHEN c.status = 'ENVIADO' THEN '4. abriu, não concluiu o cadastro'
        WHEN NOT EXISTS (SELECT 1 FROM evento_telemetria t WHERE t.usuario_id = c.aluno_id)
            THEN '5. cadastrou, nunca entrou'
        WHEN NOT EXISTS (
            SELECT 1 FROM alunos_confirmados a WHERE a.aluno_id = c.aluno_id AND a.confirmacao
        ) THEN '6. entrou, nunca confirmou viagem'
        ELSE NULL
    END AS parou_em,
    c.nome,
    c.email,
    to_char(c.enviado_em AT TIME ZONE 'America/Sao_Paulo', 'DD/MM HH24:MI') AS enviado
FROM convite c
WHERE c.status <> 'CANCELADO'
  AND (c.status <> 'ACEITO'
       OR NOT EXISTS (SELECT 1 FROM evento_telemetria t WHERE t.usuario_id = c.aluno_id)
       OR NOT EXISTS (
           SELECT 1 FROM alunos_confirmados a WHERE a.aluno_id = c.aluno_id AND a.confirmacao
       ))
ORDER BY 1, c.nome;

\echo '== 4. Uso por dia dos alunos convidados (pessoas distintas)'
SELECT
    date_trunc('day', t.ocorrido_em AT TIME ZONE 'America/Sao_Paulo')::date AS dia,
    count(DISTINCT t.usuario_id) FILTER (WHERE t.plataforma IN ('android', 'ios')) AS no_app,
    count(DISTINCT t.usuario_id) FILTER (WHERE t.plataforma = 'web') AS no_site
FROM evento_telemetria t
JOIN convite c ON c.aluno_id = t.usuario_id
GROUP BY 1
ORDER BY 1 DESC
LIMIT 14;
