# Organizador Financeiro — contexto para agentes

SaaS de finanças pessoais: agregação via Open Finance (Pluggy), categorização pela
própria Pluggy (o machine learning deles) com regras do titular e correção manual
por cima, multi-tenancy com RLS e conformidade com a LGPD.
Uso pessoal, um único tenant ativo, schema já preparado para vários.

**Estado:** Fases 0 a 3 concluídas (infra, schema, integração Pluggy,
categorização). **Desde dez/2026 não há LLM**: o Ollama foi removido e a categoria é
a da Pluggy, traduzida por um de/para. Fase 4 construída — **tela de revisão**,
**painel mensal** com tendência, **extrato** com filtros e exportação CSV,
**regras do titular** e **conta própria por evidência** —, falta conferir o
painel contra o extrato real (ver
[`docs/pendencias-no-host.md`](docs/pendencias-no-host.md)). **Pronto para
hospedar** fora do PC: login de um usuário (desligado por padrão), HTTPS por Caddy
e coleta agendada — passo a passo em [`docs/deploy.md`](docs/deploy.md), ainda sem
deploy feito. O roadmap completo e o racional das decisões estão no
[README](README.md).

Idioma: código e schema em inglês; comentários, docs e conteúdo de usuário em
pt-BR. Commits em pt-BR.

---

## Invariantes — quebrar qualquer uma destas é regressão

### 1. Gravação de transação passa por `app/services/ingestion.py`

**Nunca escreva `INSERT INTO transactions` direto.** Use
`upsert_external_transactions` (Pluggy, OFX) ou `insert_hashed_transactions`
(CSV, manual).

Essas funções carregam três regras que não estão em constraint nenhuma:

- re-sync **não** sobrescreve `category_id`, `category_source`,
  `categorization_status`, `category_confidence` nem `kind` de linha que já tem
  `category_source` (`keep_if_decided`, qualquer origem — não só `MANUAL`);
- re-sync **ressuscita** linha soft-deleted (`deleted_at = NULL`);
- `kind` é derivado do sinal do valor quando o chamador não informa.

A primeira regra vale para **qualquer** `category_source`, e não só `MANUAL`,
porque `map_transaction` não emite as colunas de categoria: o `excluded.<col>`
delas vale NULL e o status volta como `PENDING`. Com o predicado restrito a
`MANUAL`, cada coleta automática da Pluggy — a cada ~24h — devolveria o histórico
inteiro para a fila, sem erro e sem log, e desfaria o que a evidência de conta
própria e as regras decidiram.

A contrapartida importa: linha com `category_source IS NULL` **volta** para
`PENDING`. É como uma transação marcada `FAILED` (erro inesperado no job) se
re-enfileira sozinha — e é por isso que `store.apply_decision` deixa
`category_source` NULL nesse caso, e só nesse.

O caminho ponta a ponta (resposta da Pluggy → banco) está coberto em
`tests/test_pluggy_sync.py`, sob a conexão `app_user` — e não só via
`ingestion.py`, porque um sync com `INSERT` próprio passaria verde nos testes
daquele módulo e quebraria as três regras em silêncio.

### 1b. Gravação de categorização passa por `app/services/categorization/store.py`

`apply_decision` grava sete colunas de uma vez: `category_id`, `category_source`,
`categorization_status`, `category_confidence`, `categorized_at`, **`kind`** e
**`category_rule_id`**. O `kind` é o que se esquece, e é o que importa para o
dashboard — sem herdá-lo de `categories.kind`, um pagamento de fatura
classificado como "Transferências" continua contando como gasto. O
`category_rule_id` é limpo em toda escrita que não seja de regra: senão desativar
a regra devolveria à fila uma linha que outra pessoa redecidiu.

São três caminhos: `apply_decision` (palpite da Pluggy, `category_source =
'PLUGGY'`), `apply_rule_decision` / `apply_own_transfer_evidence` (regras) e
`apply_manual_decision` (titular). Os automáticos repetem `category_source IS
DISTINCT FROM 'MANUAL'` no próprio UPDATE. **Precedência: MANUAL > evidência de
conta própria > regra do titular > Pluggy.**

`category_confidence` só tem valor nas linhas que o LLM decidiu antes de dez/2026;
nenhum caminho atual o preenche. `CategorySource.LLM` fica no enum pelo mesmo
motivo: é histórico, e `POST /categorization/reset?source=LLM` o reprocessa pela
Pluggy.

`apply_manual_decision` é a irmã, para a correção do titular: mesmas colunas,
`category_source = 'MANUAL'`, status sempre `CATEGORIZED`.

O chamador grava **antes** uma linha em `categorization_reviews` com o estado
anterior. É de lá que se lê se o titular confirmou o palpite ou o corrigiu — a
única medida do acerto da Pluggy e o insumo das regras. Quem chamar
`apply_manual_decision` sem registrar a revisão destrói exatamente o dado que a
tela existe para produzir — e não há erro nem log. O único chamador é
`PATCH /transactions/{id}`, e ele faz as duas coisas na mesma transação.

`reset_categorization` é o caminho inverso, e recusa `MANUAL`.

### 2. Acesso a dado de tenant passa por `get_tenant_session`

`app/core/tenancy.py`. Ela abre transação e emite `SET LOCAL app.tenant_id`, que
é o que ativa as policies de RLS. Uma sessão obtida por `get_session` não enxerga
linha nenhuma — falha segura, mas falha.

A aplicação conecta como `app_user` (sujeito a RLS); migrations usam o owner via
`ALEMBIC_DATABASE_URL`. **Não troque `DATABASE_URL` para o owner**: o backend
verifica isso no boot e se recusa a subir (`app/core/rls_guard.py`).

Criou tabela nova com `tenant_id`? Precisa de `ENABLE ROW LEVEL SECURITY` + policy
na migration **e** do nome em `TENANT_SCOPED_TABLES` (`app/models/__init__.py`),
senão ela escapa do teste de isolamento.

**O navegador no Supabase é um segundo caminho** (migration `0009`,
[`docs/supabase.md`](docs/supabase.md)): roles `anon` (nada) e `authenticated`
(só `SELECT` em cinco tabelas, e só o tenant de `users.auth_user_id = auth.uid()`,
via `app_private.current_tenant_id()`). Toda tabela com `tenant_id` tem a policy
**restritiva** `browser_tenant_guard` para esses dois roles; tabela nova precisa
dela também, e o `GRANT` a `authenticated` é decisão de segurança — a lista está
travada em `tests/test_browser_access.py`. Escrita pelo navegador, quando vier, é
por função no banco que repete a invariante 1b, nunca `GRANT UPDATE`. Fora do
Supabase a migration cria uma imitação dos roles e de `auth.uid()`, para o teste
rodar de verdade.

### 3. Dinheiro é `NUMERIC(18,2)`, nunca float

Sinal normalizado na ingestão: negativo = saída, sempre. A resposta da origem
fica em `raw_payload` — minimizada, sem dado pessoal de terceiros (ver
"Segurança").

### 4. `kind` é separado de categoria

`INCOME` / `EXPENSE` / `TRANSFER`. O dashboard soma por `kind` e agrupa por
categoria. `TRANSFER` **nunca é inferido por palpite** — depende de saber que o
destino é conta do próprio titular. Até ser classificada, transferência conta
como gasto (o erro oposto esconderia gasto real).

A única inferência automática é por **evidência da origem**:
`counterparty_is_holder IS TRUE` (o CPF ou o nome de quem pagou/recebeu, vindo da
Pluggy, é o do titular). Aí o passo de regras do job manda a linha para
`Transferências > Transferência entre contas próprias`. O palpite "Same person
transfer" da Pluggy sem evidência é **pergunta** (`NEEDS_REVIEW`, `kind` do sinal
mantido), nunca decisão — ver `decide.decide`. "Transfers" genérico nem tem
tradução no de/para.

Categoria declara seu `kind`; a transação herda ao ser categorizada.

`OWN_TRANSFER_LABEL`, `PIX_SENT_LABEL` e `PIX_RECEIVED_LABEL` (`catalog.py`) são as
categorias que o código conhece pelo nome, e os valores de
`category_map.PLUGGY_TO_LOCAL` são rótulos qualificados. Renomear na taxonomia
desliga o comportamento — `test_seed_has_the_categories_the_code_knows_by_name` e
`test_every_target_of_the_map_exists_in_the_seeded_taxonomy` conferem o seed.

### 5. Migration e modelos não podem divergir

A migration inicial foi escrita à mão. Antes de commitar mudança de schema:

```bash
docker compose exec backend alembic revision --autogenerate -m "check"
```

O `upgrade()` gerado tem de ser `pass`. Se não for, o modelo e o banco
divergiram — corrija e **apague o arquivo gerado**.

Declarou `default=` num modelo? Declare `server_default=` junto, senão o
autogenerate propõe dropar o default do banco e todo `INSERT` em SQL cru passa a
violar `NOT NULL`.

### 6. Segurança — só local sem login, publicado só com login e HTTPS

Quem alcança a API lê e altera o extrato inteiro. O app roda de dois jeitos: **só
local, sem login** (o padrão, na máquina do titular) ou **publicado**, com login de
um usuário e HTTPS ([`docs/deploy.md`](docs/deploy.md)). Quebrar qualquer regra
abaixo abre o extrato sem erro nenhum:

- **Porta só em `127.0.0.1`, e o banco sem porta nenhuma** (`docker-compose.yml`).
  Sem o prefixo, o Docker publica em todas as interfaces e o Wi-Fi inteiro entra.
  O Postgres não é publicado: tudo o alcança por `db:5432`, na rede do compose.
  Publicá-lo abriria o superusuário — e no Windows ainda esbarra nas faixas de
  porta que o Hyper-V reserva. Hospedado, só o Caddy publica (80 e 443).
- **O navegador fala só com o Next.** A API chega por `/api/*`, que o Next repassa
  a `INTERNAL_API_URL` (`rewrites` em `next.config.mjs`). O proxy troca o `Host`
  pelo do backend e repassa `Origin` e `Cookie`.
- **`Host` conhecido** (`TrustedHostMiddleware` com `Settings.trusted_hosts`;
  `frontend/src/middleware.ts`). É o que barra DNS rebinding. Conhecidos são os
  nomes locais e os de **`PUBLIC_HOSTS`** — e o backend **recusa subir** com
  `PUBLIC_HOSTS` sem login e sem `SESSION_COOKIE_SECURE=true`
  (`Settings._public_access_needs_login`). `ALLOWED_HOSTS` continua aceitando só
  nomes locais (`_hosts_are_local`): abrir o app não pode ter um caminho que pule
  aquela checagem. O `middleware.ts` repete a regra por conta própria — nome
  público só é atendido se `GET /auth/session` disser que o login está ligado —,
  porque pelo proxy o backend vê o próprio `Host`, não o público.
- **Sessão** (`app/core/auth.py`), quando `AUTH_PASSWORD_HASH` e `AUTH_SECRET_KEY`
  estão definidos. `AuthMiddleware` exige sessão em **tudo** fora de
  `PUBLIC_PATHS` (rota nova nasce protegida); `resolve_tenant_id` tira o tenant da
  sessão e **ignora `X-Tenant-Id`**. Cookie `HttpOnly`, `SameSite=Lax`, assinado
  com HMAC de uma chave que deriva do segredo **e** do hash da senha — trocar
  qualquer um revoga toda sessão; não há outra revogação. Login com trava global
  de tentativas (`LoginThrottle`) e scrypt numa thread.
- **Escrita de outra origem é recusada** (`app/core/security.py`). O CORS esconde
  a resposta, mas não impede a execução de um POST simples.
- **`raw_payload` por lista de permissão** (`mappers.RAW_TRANSACTION_FIELDS`). O
  que a Pluggy manda em `paymentData` — nome, CPF/CNPJ, agência e conta de quem
  pagou ou recebeu — não chega ao banco. Campo novo só entra por decisão
  explícita, nunca por ter aparecido na resposta. A migration `0006` limpou o
  histórico com uma cópia congelada da lista; não a edite junto.
- **Erro de configuração não ecoa o ambiente.** `Settings` tem
  `hide_input_in_errors=True`: o erro de um validador de modelo repetiria todas as
  variáveis, segredos inclusive, no log do container que se recusou a subir.
- **`counterparty_is_holder` é só o booleano.** O sync compara o documento e o
  nome da contraparte com os do titular (`taxNumber`/`owner` das contas) **em
  memória**, em `mappers.counterparty_is_holder`, e grava apenas o resultado.
  `HolderIdentity` tem `repr` que mostra só contagens, para um traceback não levar
  CPF ao log. Não persista o documento "para depurar": o diagnóstico mostra
  contagens (`GET /pluggy/diagnostics` → `titular`, `contraparte`).
- **CSP com nonce** (`frontend/src/middleware.ts`). Cada request ganha um nonce; o
  Next o lê do cabeçalho do request e o põe nos scripts que gera, e
  `'strict-dynamic'` barra o resto — inclusive `onerror=` injetado por uma
  descrição mal escapada. Depende de **toda tela ser dinâmica** (`layout.tsx`
  força `dynamic`): página estática sai sem nonce e não hidrata. `style-src` aceita
  `unsafe-inline` porque as barras usam `style=""`; `script-src`, nunca.

Testes: `tests/test_api_security.py`, `tests/test_api_auth.py`,
`tests/test_auth_pure.py`, `tests/test_config.py`,
`tests/test_pluggy_mappers.py`, `tests/test_pluggy_sync.py` e
`tests/test_migrations.py`.

---

## Comandos

```bash
docker compose up -d --build
```

```bash
docker compose exec backend alembic upgrade head
```

```bash
docker compose exec backend pytest -q
```

```bash
docker compose exec backend ruff check . --fix
```

```bash
docker compose exec frontend npm run typecheck
```

O typecheck só existe no modo dev (ver "Particularidades": a imagem de produção não
carrega TypeScript nem código-fonte).

- Frontend <http://localhost:3000> (abre o painel; o diagnóstico do setup está em
  `/diagnostico`) · API <http://localhost:8000/docs>
- `psql`: `docker compose exec db psql -U postgres -d finance`

## Particularidades do ambiente

- **Duas máquinas, e só uma tem o dado real.** O código é escrito numa máquina de
  desenvolvimento (Windows) que roda a stack em Docker com dados sintéticos — a
  suíte, o typecheck e as telas dá para conferir ali antes do push. O app de
  verdade (banco com o extrato) roda em **outra** máquina, que a
  sessão não alcança. Mudança que exija comando lá (rebuild, migration,
  conferência com dado real) entra em
  [`docs/pendencias-no-host.md`](docs/pendencias-no-host.md) no mesmo commit —
  é a única lista que o titular consulta antes de subir o app.
- **O `.env` da máquina de desenvolvimento** tem senhas descartáveis e nenhuma
  credencial da Pluggy. O banco não publica porta, então a 5432 de outro projeto
  não atrapalha.
- **`.gitattributes` força LF.** Sem ele, um clone no Windows com
  `core.autocrlf=true` quebra o script de init do Postgres (`/bin/bash^M`).
  Script que reescreve arquivo do repo no Windows deve gravar com `newline="\n"`.
- **Docker Desktop** pode não estar rodando; precisa ser iniciado à mão no Windows.
- **Node não está instalado no host do app.** O frontend só roda em container.
- **O frontend tem dois modos, e o padrão é produção.** `docker-compose.yml` sobe o
  alvo `prod` do `frontend/Dockerfile` (`next build`, `output: "standalone"`,
  `node server.js`, usuário `node`) — é o que a máquina de uso roda. A máquina de
  desenvolvimento põe `COMPOSE_FILE=docker-compose.yml;docker-compose.dev.yml` no
  `.env` e ganha `next dev` com bind mount e polling. Duas consequências:
  o destino do proxy `/api` (`INTERNAL_API_URL`) é lido **no build** (é `ARG` no
  Dockerfile); e mudança de frontend só chega à máquina de uso com
  `docker compose up -d --build frontend`. `PUBLIC_HOSTS`, ao contrário, o
  `middleware.ts` lê em runtime.
- **Hospedado é uma terceira sobreposição**, `docker-compose.hosting.yml` (Caddy
  com HTTPS, backend sem `--reload`, `restart: unless-stopped`), ligada por
  `COMPOSE_FILE` no `.env` do servidor. Ver `docs/deploy.md`.
- **Banco no Supabase é outra sobreposição**, `docker-compose.supabase.yml`:
  o backend do PC passa a usar `SUPABASE_DATABASE_URL` e
  `SUPABASE_ALEMBIC_DATABASE_URL`; o Postgres local continua de pé e as variáveis
  `TEST_*` apontam para ele. Ver `docs/supabase.md`.
- **`oracle-a1.yml` tenta criar a VM Arm grátis da Oracle** em agendamento
  (`infra/oracle/launch_a1.py`, lock próprio com hash). Só roda com a variável
  `OCI_LAUNCH_ENABLED=true` e se desliga ao conseguir. O log é público: o script
  não imprime nada que venha da Oracle — não acrescente debug. Ver
  `docs/oracle-a1.md`.
- **Server Component roda em UTC.** Data e hora formatadas no servidor passam por
  `formatDate` (`lib/api.ts`), que fixa `FUSO = "America/Sao_Paulo"`; o "mês
  corrente" sai de `lib/periodo.ts`. `toLocaleString` sem `timeZone` mostra três
  horas adiantado.
- **`.env` é gitignored** e contém a senha real do banco. `.env.example` tem
  placeholders. Nunca commite o primeiro.
- **Novo módulo de teste com `async def`** precisa de
  `pytestmark = pytest.mark.asyncio(loop_scope="session")` no topo, senão o
  asyncpg quebra com "attached to a different loop". Teste síncrono não pode
  ficar num módulo com esse marcador — use `tests/test_ingestion_pure.py`,
  `tests/test_pluggy_pure.py`, `tests/test_pluggy_mappers.py`,
  `tests/test_categorization_pure.py`, `tests/test_dashboard_pure.py` ou
  `tests/test_config.py`.
- **`docker compose restart` não relê o `.env`.** As variáveis são injetadas na
  criação do container; depois de editar o arquivo é
  `docker compose up -d --force-recreate backend`. E `get_settings()` é
  `lru_cache`, então mesmo dentro do processo não há recarga.
- **Nos binds do asyncpg, use tipos Python de verdade.** `'2026-08-01'` como
  string numa coluna `date` levanta `AttributeError: 'str' object has no
  attribute 'toordinal'` — o psycopg aceitaria, o asyncpg não. Data literal
  *dentro* da string SQL funciona; como parâmetro, não.
- **Pooler em modo transação** (Supavisor na 6543, PgBouncer): ligue
  `DATABASE_TRANSACTION_POOLER=true`, senão o asyncpg reusa prepared statements
  entre conexões e quebra (`app/core/db.connect_args`). O `SET LOCAL` do tenant
  continua valendo. `tests/test_transaction_pooler.py` só roda com
  `TEST_TRANSACTION_POOLER=true` e a URL de teste atrás de um pooler.
- **Coleta agendada** (`app/services/sync_schedule.py`), com
  `SYNC_INTERVAL_HOURS` > 0: uma task no lifespan que reserva as conexões vencidas
  em `last_synced_at` (`FOR UPDATE SKIP LOCKED`, como o botão) e chama o mesmo
  `runner.schedule_sync`, com `chain_categorization` como gancho. Sem credenciais
  da Pluggy, só loga um aviso.
- **Mock de HTTP é `httpx.MockTransport`**, que já vem no httpx. Não adicione
  `respx` nem `pytest-httpx`: o `AsyncClient` injetável que ele exige é o mesmo
  mecanismo que o teste ponta a ponta do sync usa.
- **Dependência do Python entra pelo lock.** A imagem instala
  `backend/requirements-dev.lock` com `--require-hashes`; os `requirements*.txt`
  são só a entrada da resolução. Mexeu num deles? Regere o lock com o comando do
  cabeçalho dele (atualizando a data do `--exclude-newer`), senão a CI falha.
- **CI** (`.github/workflows/ci.yml`): ruff, lock em dia, `alembic upgrade head`
  + `alembic check`, pytest contra Postgres 16 com o `app_user` de verdade,
  typecheck e `next build`. Actions fixadas por SHA de commit.

---

## Fase 2 — como a integração Pluggy funciona

Referência de API em [`docs/pluggy-api.md`](docs/pluggy-api.md) — **não trabalhe
de memória**: o que foi medido contra a API real está marcado com 🔬 lá, e é onde
os palpites de planejamento foram corrigidos.

Três camadas, com fronteira rígida porque cada uma muda por um motivo diferente:

| Módulo | Muda quando | Conhece |
|---|---|---|
| `pluggy/client.py` | a API da Pluggy muda | httpx, settings |
| `pluggy/mappers.py` | o schema muda, ou a convenção de sinal | nada (puro) |
| `pluggy/sync.py` | a orquestração muda | client + mappers + ingestion |
| `pluggy/runner.py` | — | é a única parte que fala com o event loop |

O que é fácil de quebrar sem saber:

- **`upsert_external_transactions` olha só `rows[0].keys()`** para decidir o que o
  `ON CONFLICT` atualiza. Por isso `map_transaction` monta um literal com todas as
  chaves sempre, `None` onde não há dado, e tem um `assert` contra
  `TRANSACTION_ROW_KEYS`. Omitir chave faz coluna sumir do UPDATE em silêncio.
- **Nenhuma chamada HTTP acontece com transação de banco aberta.** Uma sessão por
  unidade de trabalho; a Pluggy é chamada entre elas. É o que torna o sync
  retomável e o que evita conexão `idle in transaction` por minutos.
- **O parse do JSON usa `parse_float=Decimal`** para dinheiro nunca virar float —
  e por isso `jsonable()` existe, para o `Decimal` conseguir entrar num JSONB.
- **`asyncio.create_task` precisa de referência forte** (`runner._tasks`), senão o
  GC pode coletar a task no meio e o sync para sem erro e sem log.
- **A validação de parâmetros da Pluggy é estrita**: mandar uma chave a mais na
  query derruba a chamada com 400. Não mande nada "por via das dúvidas".

O sync **lê, não atualiza**: `PATCH /items` é recusado no tier pessoal
(`REQUEST_REFRESH_BY_DEFAULT = False`). A frequência é da Pluggy, anunciada em
`bank_connections.next_auto_sync_at`.

### Endpoint temporário

`GET /pluggy/diagnostics` (`app/api/v1/pluggy_diagnostics.py`) despeja a resposta
da Pluggy ao lado do que seria gravado. Foi escrito para a validação da Fase 2 e
continua útil para depurar connector novo. **Desligado por padrão**: responde 404
até `ENABLE_PLUGGY_DIAGNOSTICS=true`. Mesmo ligado, passa pelos filtros da
gravação — sem `taxNumber`, `owner` nem `paymentData` de terceiros — e nunca
devolve valor de segredo, só nomes de campo.

### Limitações conhecidas

- **Exclusão na origem não é detectada.** A Pluggy só reporta remoção via webhook,
  fora do desenho. O sync nunca escreve `deleted_at` — e o upsert o *limpa*.
- **O lock de sync é por processo** (`runner._tasks`). Com `uvicorn --workers > 1`
  dois syncs simultâneos da mesma conexão passam a ser possíveis: inofensivos
  graças ao upsert, mas dobram a cota consumida.
- **O de/para de categorias é 1:1**, porque `categories.pluggy_category_id` é uma
  coluna só. Onde a taxonomia deles é mais fina, a categoria fica sem mapeamento.
- **`dedup_seq` é numerado por lote** (`app/services/ingestion.py`). Reimportar o
  mesmo arquivo é no-op, mas dois extratos com sobreposição *parcial* podem
  descartar uma ocorrência legítima. Só importa se a importação OFX/CSV virar
  caminho principal — o sync da Pluggy não usa esse caminho.

---

## Fase 3 — como a categorização funciona

**Sem LLM desde dez/2026.** A categoria é a que a Pluggy atribuiu (o machine
learning deles), gravada pelo sync em `transactions.pluggy_category_name` e
traduzida para a nossa taxonomia por `PLUGGY_TO_LOCAL`
(`app/services/pluggy/category_map.py`). Não há chamada externa na categorização:
o job é rápido e determinístico.

| Módulo | Muda quando | Conhece |
|---|---|---|
| `pluggy/category_map.py` | a taxonomia de um dos lados muda | o dicionário; SQLAlchemy só no relatório |
| `categorization/catalog.py` | a taxonomia muda | SQLAlchemy (só leitura) |
| `categorization/decide.py` | a regra de `NEEDS_REVIEW` muda | nada (puro) + o de/para |
| `categorization/rules.py` | as regras do titular mudam | SQLAlchemy |
| `categorization/store.py` | as colunas de categorização mudam | SQLAlchemy |
| `categorization/job.py` | a orquestração muda | todos acima |
| `categorization/runner.py` | — | é a única parte que fala com o event loop |

O que é fácil de quebrar sem saber:

- **O de/para é N:1 e por nome.** A chave é o `category` em inglês que vem em cada
  transação; o valor, um rótulo qualificado nosso. Várias categorias deles podem
  cair numa nossa. `categories.pluggy_category_id` (1:1, da época em que o de/para
  só comparava palpites com o LLM) **não é mais lido nem escrito**.
- **Sem tradução = pergunta.** Categoria da Pluggy fora do dicionário, ou
  transação que a Pluggy não categorizou, vai para `NEEDS_REVIEW` **sem
  categoria** e com o `kind` do sinal. Mapear "por via das dúvidas" troca uma
  pergunta por um total errado que ninguém nota. O relatório
  (`POST /categories/pluggy-map`, e o passo 7 do sync) lista em `unmatched_pluggy`
  o que falta traduzir.
- **Pix pelo sinal.** "Transfer - PIX" não diz a direção: positivo vira
  `Receitas > Pix recebido`, negativo `Outros > Pix enviado`. Os dois são
  **pergunta** ("de quem veio?", "com o que foi gasto?"), com o `kind` da categoria.
  A resposta do titular costuma virar regra.
- **TRANSFER não vem de palpite.** "Transfers" genérico e "Other" ficam fora do
  de/para de propósito; "Same person transfer" entra, mas sem evidência é
  pergunta. "Credit card payment" e investimentos são adotados — é o que tira a
  fatura e a aplicação dos gastos.
- **`kind` é herdado da nossa categoria** ao gravar (invariante 1b), não da semântica
  da Pluggy: ela trata investimento como gasto, nós como TRANSFER.
- **Decisão da Pluggy é preservada no re-sync** (`keep_if_decided`). Se eles
  mudarem a categoria de uma transação já decidida, o app não acompanha; reprocessar
  é `POST /categorization/reset?source=PLUGGY`.

Endpoints: `POST /categorization/run` (202, `limit` opcional),
`GET /categorization/status`, `POST /categorization/reset` (`source`, default
`PLUGGY`; `LLM` reprocessa o histórico antigo; recusa `MANUAL`). O sync encadeia a
categorização ao terminar em `SUCCESS` com escrita — o gancho é
`chain_categorization` em `app/api/v1/connections.py`, e mora lá, e não em
`pluggy/runner.py`, porque aquele pacote não deve conhecer a fila.

### Limitações conhecidas

- **O lock é por processo**, chaveado por tenant. Mesma ressalva do sync com
  `uvicorn --workers > 1`.
- **"Shopping" é balde.** 🔬 No extrato real absorveu 50 de 333 linhas, inclusive
  compra de investimento e recarga de transporte. É adotado como `Compras`; o
  conserto é regra do titular.
- **"Pension"/"Retirement" sem tradução**: qual é previdência privada (TRANSFER) e
  qual é aposentadoria (receita) não dá para afirmar sem medir. Vão para a revisão.
- **`Investimentos` é `TRANSFER`, e a fronteira com o rendimento depende da
  Pluggy**: "Proceeds interests and dividends" é receita; "Investments" e afins,
  transferência. Se eles errarem a fronteira, é regra do titular.
- **O histórico do LLM** (linhas `category_source = 'LLM'`, com
  `category_confidence`) fica no banco e continua valendo. As medições da época
  estão no README e em `docs/fases-3-5.md`.

## Fase 4 — regras do titular e conta própria

O job (`categorization/job.py`) roda um **passo de regras antes do palpite da
Pluggy**, numa unidade de trabalho própria:

1. **evidência** (`store.apply_own_transfer_evidence`): toda linha com
   `counterparty_is_holder IS TRUE` e fonte ≠ MANUAL vira conta própria (`RULE`,
   `category_rule_id` NULL), inclusive palpites da Pluggy e decisões antigas do
   LLM; a que perdeu a
   evidência (re-sync com contraparte corrigida) volta para a fila;
2. **regras do titular** (`rules.apply_rules`) sobre o que não tem decisão.

O que sobra `PENDING` fica com o palpite da Pluggy. Uma regra nasce de uma resposta:
`PATCH /transactions/{id}` com `rule_pattern` cria uma `CategoryRule` CONTAINS e a
aplica na hora às linhas `NULL`/`PLUGGY`/`LLM` que casam. `PATCH /rules/{id}` desativa
(`reset_rule_decisions`, só o que ela decidiu) ou reativa.

O que é fácil de quebrar sem saber:

- **Casar é por `fold`** (`app/core/text.py`): caixa alta, sem acento, espaços
  colapsados — a mesma função que o sync usa para o nome do titular. O padrão é
  gravado já dobrado. Avaliação em Python, não SQL: o Postgres não tem `unaccent`.
- **Ordem de avaliação**: `priority`, depois o trecho **mais longo** primeiro,
  depois o mais antigo. Sem o comprimento, "IFOOD MERCADO" nunca venceria "IFOOD".
- **A regra herda o `kind` da categoria.** Com o `kind` sobreposto na correção, o
  `PATCH` recusa a regra (400) — os próximos sairiam diferentes deste.
- **Recusa antes de escrever.** Trecho curto (< `MIN_PATTERN_LENGTH`), que não
  aparece na descrição ou com `kind` sobreposto: 400 sem revisão nem correção
  gravadas pela metade.
- **Desativar não dispara o job no mesmo request.** A sessão da dependency só
  confirma no teardown; a tela chama `POST /categorization/run` num request à
  parte, depois.
- **No painel, conta própria sai de tudo** (`dashboard.summarize` →
  `own_transfer`), mas só com `kind = TRANSFER`: a sugestão sem evidência fica nos
  totais até a resposta. No extrato, `hide_own_transfers` usa `IS DISTINCT FROM`
  para não esconder linha sem categoria.

## Fase 4 — como a revisão funciona

Duas partes: a fila de revisão com a correção manual (esta seção) e o painel
(a seguinte).

`PATCH /transactions/{id}` (`app/api/v1/transactions.py`) é o único caminho que
grava `category_source = 'MANUAL'`. Ele faz duas escritas na mesma transação, e a
ordem não é negociável:

1. `INSERT` em `categorization_reviews` com o estado **anterior**
   (`previous_category_id`, `previous_kind`, `previous_source`, `previous_status`,
   `previous_confidence`);
2. `store.apply_manual_decision`, que sobrescreve.

Sem o passo 1, depois do UPDATE não dá para saber se o titular **confirmou** o
palpite automático ou o **corrigiu** — e é essa diferença, e só ela, que mede o
quanto a categoria da Pluggy acerta. (`previous_confidence` só tem valor nas
respostas a decisões do LLM antigo.)

O que é fácil de quebrar sem saber:

- **`categorization_reviews` não tem `UPDATE` concedido ao `app_user`** (migration
  `0005`). O log é append-only por privilégio, não por convenção: corrigir de novo
  acrescenta linha, nunca reescreve. Precisa da tabela em `TENANT_SCOPED_TABLES`,
  senão o teste de RLS não a olha.
- **Confirmar a sugestão também grava.** Uma tela que só registrasse discordância
  mediria erro com numerador sem denominador. O botão "Confirmar" existe para isso,
  e por isso custa um clique.
- **`GET /categories` reusa `load_catalog`**, o mesmo carregamento em que o de/para
  da Pluggy resolve os rótulos. É o que garante que o humano escolha da mesma
  lista que a categorização automática pode produzir; duas listas montadas por
  caminhos diferentes divergiriam na primeira categoria criada, e a correção
  deixaria de ser comparável. Só categorias ativas — transação apontando para uma desativada mostra
  "categoria inativa" em vez de um nome inventado.
- **A regra de `NEEDS_REVIEW` não é recomputada no cliente.** A tela mostra o
  palpite da Pluggy como fato cru e a pergunta pronta do backend
  (`review_question`); o veredito vive em `decide.decide` e em nenhum outro lugar.
- **`kind` é editável na tela, separado da categoria.** O default é herdado de
  `categories.kind`; o override existe porque só o titular sabe se um Pix foi para
  conta própria (TRANSFER) ou para pagar alguém (despesa).
- **Corrigir também acontece em `/transacoes`**, e não só na fila: um palpite
  errado da Pluggy que tem tradução no de/para nunca entra em `NEEDS_REVIEW`, e
  sem esse caminho ficaria sem conserto.

Frontend em `frontend/src/`: `lib/api.ts` (tipos, formatação, `BROWSER_API =
"/api"`), `lib/server.ts` (`serverFetch` e `getSession`: só para Server Component,
repassa o cookie de sessão e manda para `/login` no 401),
`lib/periodo.ts` (mês corrente, deslocar, nomes de mês e dia),
`components/category-picker.tsx` (o controle que grava, com "sempre assim com
[trecho]"), `components/row-editor.tsx` (`EditableRow`: a linha do extrato com o
editor fechado), `components/categorize-button.tsx`, `components/rule-toggle.tsx`,
`components/trend-chart.tsx`, `components/page-head.tsx` e `components/nav.tsx` +
`nav-links.tsx`. O alias `@/*` aponta para `src/`. Constante usada por Server
Component mora em `lib/api.ts`, nunca num módulo `"use client"`: importada de lá,
ela chega como referência de cliente, não como valor.

- **A barra de topo mora no `layout.tsx`**, não em cada página. Ela busca a
  contagem da revisão e os avisos de consentimento/conexão; o layout não
  re-renderiza numa navegação comum, mas re-renderiza em `router.refresh()`, que é
  o que todo controle que grava chama. Página nova não importa `Nav`.
- **O editor do extrato é preguiçoso.** `EditableRow` carrega `GET /categories` na
  primeira abertura (promessa em cache no módulo) e abre numa linha própria, de
  largura total. Passar a taxonomia para cada linha, como antes, punha 5 mil
  `<option>` no DOM para corrigir uma.

## Fase 4 — como o painel soma

`GET /dashboard/summary` (`app/api/v1/dashboard.py`) e a tela `/painel`. **Soma de
dinheiro passa por `app/services/dashboard.py`** e por nenhum outro lugar: o
frontend só formata, e a única conta que faz é a proporção de cada barra.

O que é fácil de quebrar sem saber:

- **A soma é por `kind`, com sinal — nunca pelo sinal do valor.** Estorno
  categorizado como despesa é `EXPENSE` positivo e *abate* o gasto. Separar
  "entradas" e "saídas" pelo sinal o contaria como receita.
- **`TRANSFER` fica fora de `net`**, e vem à parte com `inflow`/`outflow`. A conta
  própria sai até daí, para `own_transfer` (ver a seção de regras).
- **`current_balance` é fotografia, não fluxo**: `accounts.balance` das contas
  BANK em BRL, ignorando o período; `None` com filtro de cartão. Não fecha com
  `net`, e a tela diz isso.
- **Linha sem decisão entra no total e é declarada.** `PENDING`, `NEEDS_REVIEW` e
  `FAILED` têm `kind` provisório — o do sinal, ou o palpite que pediu revisão.
  Tirá-las esconderia gasto real (invariante 4); por isso cada total traz
  `undecided_total` *dentro* dele, e a tela diz quanto do número é palpite.
- **Só BRL entra nos totais.** Linha em outra moeda é contada em
  `other_currency_count` e não aparece nos contadores de pendência — a tela diz
  que as pendentes "já estão nos totais", e a em dólar não está.
- **`summarize` é pura, `load_summary` consulta.** A aritmética está coberta em
  `tests/test_dashboard_pure.py`; o período, o filtro de conta e o RLS, em
  `tests/test_api_dashboard.py`.
- **Não há índice com `kind`, e não precisa.** Com 50 mil linhas por tenant
  (sintéticas), a consulta de um mês usa `ix_transactions_tenant_date` e roda em
  menos de 1 ms. Reavaliar só se a medição com o volume real disser outra coisa.
- **O filtro por categoria é o drill-down.** Cada categoria abre `/transacoes` com
  `category_id`, período e `kind` — o mesmo recorte do número clicado, na tela
  onde a linha se corrige.
- **A série mensal reusa `summarize`.** `GET /dashboard/monthly` agrupa por
  `date_trunc('month', date)` em `load_monthly` e monta cada mês com
  `summarize_by_month`, que preenche mês sem lançamento com zero. Uma segunda
  aritmética para o gráfico divergiria do card do mês. Limite: 36 meses.
- **A exportação CSV** (`GET /transactions/export.csv`) usa os mesmos filtros da
  lista (`transaction_filters`), sem paginação. Formato para o Excel em pt-BR:
  `;`, vírgula decimal, data `dd/mm/aaaa` e BOM. Célula de texto que começa com
  `= + - @` ganha `'` na frente (`_text_cell`) — a descrição vem do banco do
  terceiro e não pode virar fórmula na planilha.

## Fase 5

Contexto acumulado em [`docs/fases-3-5.md`](docs/fases-3-5.md): o que já está
decidido e o que segue em aberto na LGPD. **Nada disso está implementado** — leia
antes de projetar algo que já tem decisão tomada, mas não comece a fase sem o
usuário pedir.

Um destaque, porque é fácil de errar sem ler: o login é de **um** usuário, com o
tenant padrão fixo na sessão (`DEFAULT_TENANT_ID`). Com o login desligado,
`X-Tenant-Id` é confiado cegamente e só há recusa quando `ENVIRONMENT=production`
— o que segura isso é o acesso só local. Vários usuários pagantes seguem fora de
escopo (ver a invariante 6).

## Fora de escopo no MVP

Plano comercial da Pluggy · embeddings na pipeline (as regras já existem) ·
multi-tenancy real com vários usuários pagantes — só o schema preparado ·
categorização por LLM, local ou por API externa (removida em dez/2026: a
categoria é a da Pluggy, com regras e correção do titular por cima).
