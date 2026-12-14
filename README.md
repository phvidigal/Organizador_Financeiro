# Organizador Financeiro

SaaS de finanças pessoais com agregação via Open Finance (Pluggy), categorização
automática pela própria Pluggy — com regras e correção do titular por cima — e
conformidade com a LGPD desde o schema.

**Estado atual: Fases 0 a 3 concluídas** — infraestrutura, modelagem, integração
com a Pluggy e categorização. Até dez/2026 a categoria vinha de um LLM local
(Ollama); ele foi removido, e hoje ela é a da Pluggy traduzida por um de/para. A
Fase 4 está construída — fila de revisão,
painel mensal, regras do titular e transferência entre contas próprias por
evidência —, e falta conferir o painel contra o extrato real.

## Stack

| Camada | Tecnologia |
|---|---|
| Backend | Python 3.12 · FastAPI · SQLAlchemy 2.0 (async) · Alembic |
| Banco | PostgreSQL 16, com Row-Level Security por tenant |
| Frontend | Next.js 15 (App Router) · TypeScript |
| Agregação | Pluggy — tier pessoal "Meu Pluggy" |
| Categorização | Categoria da Pluggy (ML deles) + de/para + regras do titular |

## Como rodar

Pré-requisito: Docker Desktop. Node e Python **não** precisam estar no host —
ambos rodam em container.

```bash
cp .env.example .env
```

Ajuste o `.env` — no mínimo `APP_DB_PASSWORD`, e a mesma senha dentro de
`DATABASE_URL`. As credenciais da Pluggy só são necessárias a partir da Fase 2.

> O role `app_user` é criado pelo entrypoint do Postgres, que só roda com o
> volume vazio. Trocar `APP_DB_PASSWORD` depois do primeiro `up` exige
> `ALTER ROLE app_user WITH PASSWORD '...'` ou um `docker compose down -v`.

Depois:

```bash
docker compose up -d --build
```

Aplique as migrations:

```bash
docker compose exec backend alembic upgrade head
```

- Frontend: <http://localhost:3000> — abre o painel: o mês por receita, despesa e
  categoria; <http://localhost:3000/diagnostico> é o diagnóstico das três conexões
- API: <http://localhost:8000/docs>

O frontend sobe como **build de produção** (`next build` + servidor standalone):
páginas já compiladas, sem vigiar arquivo. É o modo da máquina de uso. Mudou o
código do frontend? `docker compose up -d --build frontend`.

**Na máquina de desenvolvimento**, para ter `next dev` com hot reload, ponha no
`.env`:

```bash
COMPOSE_FILE=docker-compose.yml;docker-compose.dev.yml
```

(`:` no lugar de `;` fora do Windows.) A partir daí todo `docker compose ...` usa
a sobreposição [`docker-compose.dev.yml`](docker-compose.dev.yml), que monta o
código e roda `npm run dev`. É também o modo em que `docker compose exec frontend
npm run typecheck` funciona — a imagem de produção não carrega o TypeScript.

Testes:

```bash
docker compose exec backend pytest -v
```

**Hospedar fora do PC** — para o app continuar no ar com o computador desligado:
[`docs/deploy.md`](docs/deploy.md) (servidor com Docker, login, HTTPS e coleta
agendada).

## Arquitetura

```
Pluggy (transações + categoria) ──► FastAPI ──► PostgreSQL
                                       │  de/para + regras do titular
                                       ▲
                                Next.js (painel, revisão)
```

## Decisões de modelagem

O detalhamento está nos comentários de [`backend/app/models/`](backend/app/models/)
e da [migration inicial](backend/alembic/versions/). Em resumo:

**Multi-tenancy com RLS.** Toda tabela tem `tenant_id`, e o PostgreSQL impõe o
isolamento por policy — não a aplicação. Um `WHERE` esquecido numa query retorna
vazio em vez de vazar dado de outro tenant. A aplicação conecta como `app_user`,
que não é dono das tabelas; o owner (usado só pelas migrations) ignora RLS por
design. Se a aplicação conectasse como owner, o RLS não bloquearia nada.

E como essa diferença é invisível em runtime — o app funcionaria perfeitamente
enxergando todos os tenants —, o backend verifica no startup se o role da conexão
pode ignorar as policies e **se recusa a subir** se puder
([`rls_guard.py`](backend/app/core/rls_guard.py)). Trocar `DATABASE_URL` para o
owner numa depuração e esquecer de voltar é o cenário realista; um container que
não sobe custa dez minutos, isolamento desligado em silêncio pode levar meses
para ser notado.

**Só local sem login; publicado, só com login e HTTPS.** Quem alcança a API lê o
extrato inteiro. Por padrão o app não pede senha e só a própria máquina o alcança:
as portas escutam só em `127.0.0.1`, o banco nem é publicado no host, o backend e
o Next recusam `Host` desconhecido (o que barra DNS rebinding) e escrita vinda de
outra origem é recusada (CSRF). Para hospedar fora do PC há login de um usuário —
senha com scrypt, sessão em cookie assinado `HttpOnly` — e o backend se recusa a
subir com um nome público (`PUBLIC_HOSTS`) sem login e sem cookie `Secure`. O
navegador fala só com o Next; a API passa pelo proxy `/api`. Passo a passo em
[`docs/deploy.md`](docs/deploy.md).

**Sem dado pessoal de terceiros.** A resposta da Pluggy traz nome, CPF/CNPJ e
conta de quem mandou e recebeu cada Pix. `raw_payload` guarda a transação por
lista de permissão, e isso não entra: o que a origem acrescentar amanhã fica de
fora até alguém decidir o contrário.

**Valores em `NUMERIC(18,2)`.** Nunca float. Ponto flutuante binário não
representa `0,10` exatamente e o erro acumula em soma de extrato.

**Deduplicação em duas constraints, não uma.** A natureza do identificador muda
com a origem:

- *Pluggy e OFX* têm identificador estável (UUID, FITID) → índice parcial único em
  `(tenant_id, source, external_id)`, e a gravação é **upsert**, porque transação
  da Pluggy muda depois de criada (`PENDING` → `POSTED`, valor corrigido).
- *CSV e entrada manual* não têm identificador. O óbvio seria
  `UNIQUE(conta, data, valor, descrição)` — que **rejeita dado legítimo**: dois
  cafés de R$ 12,00 no mesmo dia são duas transações reais. A solução é
  `dedup_hash` (sha256 dos campos normalizados) somado a `dedup_seq`, que numera
  ocorrências repetidas dentro do lote. Reimportar o mesmo arquivo regenera os
  mesmos pares e colide; repetições genuínas recebem seq distintos e entram.

**`kind` separado da categoria.** `INCOME` / `EXPENSE` / `TRANSFER` é campo
próprio, não uma categoria. No Brasil, Pix e pagamento de fatura dominam o extrato
sem serem gasto: sem esse campo, um Pix de R$ 2.000 entre contas do próprio
titular apareceria como R$ 2.000 de despesa numa conta e R$ 2.000 de receita na
outra. É também o que torna seguro contar cada compra do cartão como despesa na
data da compra — o pagamento da fatura entra como `TRANSFER` e não soma de novo.

A categoria declara seu `kind` (tudo sob "Transferências" é `TRANSFER`), e a
transação herda ao ser categorizada. Na ingestão, o `kind` sai do sinal do valor;
`TRANSFER` nunca é inferido automaticamente, porque nenhuma origem de dado diz
sozinha que o destino é conta do próprio titular. Até ser classificada, a
transferência conta como gasto — o erro oposto esconderia gasto real.

**O upsert nunca sobrescreve categoria manual — nem `kind` manual.** A correção
manual do usuário é a base de regras e de treino das Fases 3 e 4. Uma
re-sincronização apagá-la seria uma perda silenciosa.

**Re-sync ressuscita transação excluída.** `deleted_at` significa "sumiu na
origem"; se a instituição voltou a reportá-la, ela existe de novo, e escondê-la
deixaria o extrato com um saldo que não fecha. Isso vale enquanto o soft delete
tiver esse único significado — no dia em que existir "excluir" na interface, a
exclusão do usuário precisa de coluna própria.

**Dois eixos de categorização.** `categorization_status` ("já processei?") e
`category_source` ("quem decidiu: Pluggy, regra ou humano?" — e LLM, no histórico).
Separados porque é o que permite medir o acerto da categorização automática contra
a correção manual.

## Estrutura

```
backend/     FastAPI, modelos, migrations e testes
frontend/    Next.js
infra/       Script de inicialização do Postgres (cria o role da aplicação)
legacy/      Protótipo SQLite original, apenas como referência
```

## Roadmap

- [x] **Fase 0** — Docker Compose, `.env.example`, Alembic
- [x] **Fase 1** — Schema, RLS, constraints de deduplicação, seed de categorias
- [x] **Fase 2** — Integração Pluggy: conexão de conta, sync de transações,
      avaliação da categorização nativa
- [x] **Fase 3** — Categorização com fila de revisão. Feita com Ollama
      (`qwen3.5:9b`) até dez/2026; hoje é a categoria da Pluggy traduzida por
      de/para, com o que ela não sabe indo para a revisão
- [ ] **Fase 4** — Dashboard, filtros e tela de revisão de categorias · ⏳ falta
      conferir o painel contra o extrato real
  - [x] tela de revisão e correção manual (`PATCH /transactions/{id}`,
        `categorization_reviews`)
  - [x] painel mensal (`GET /dashboard/summary`, `/painel`): filtro por mês e
        conta, categoria como drill-down para o extrato, saldo em conta
  - [x] transferência entre contas próprias por evidência (CPF/nome da
        contraparte), fora de todos os totais
  - [x] regras do titular: "sempre assim com [trecho]" na revisão, `/regras`
  - [x] `Pix enviado` como despesa, com a pergunta "com o que foi gasto?"
  - [x] extrato com filtros de período, natureza e situação, agrupado por dia,
        e exportação CSV (`GET /transactions/export.csv`)
  - [x] tendência dos últimos 6 meses no painel (`GET /dashboard/monthly`)
  - [x] avisos globais de consentimento perto de expirar e de conexão em erro
- [x] **Hospedagem fora do PC** (preparada, sem deploy feito): login de um
      usuário, proxy `/api`, HTTPS com Caddy, coleta agendada da Pluggy, CI,
      dependências do Python travadas com hash e CSP com nonce —
      [`docs/deploy.md`](docs/deploy.md)
- [ ] **Fase 5** — LGPD: criptografia em repouso, retenção e registro de consentimento

O contexto já levantado para as Fases 4 e 5 — decisões tomadas, questões em
aberto e as armadilhas de cada uma — está em
[`docs/fases-3-5.md`](docs/fases-3-5.md). A referência da API Pluggy, com marcação
do que foi verificado na doc oficial e do que ainda precisa ser confirmado, está
em [`docs/pluggy-api.md`](docs/pluggy-api.md).

### Como o painel soma

Receita e despesa somadas **por `kind`, com sinal**, e agrupadas por categoria com
a raiz da árvore como subtotal. `TRANSFER` fica fora do resultado e aparece à
parte, como "entrou X, saiu Y" — pagamento de fatura, Pix entre contas próprias e
aplicação em investimento são dinheiro mudando de lugar.

Duas escolhas que não são óbvias:

- **O sinal não decide o lado.** Um estorno do iFood categorizado como
  `Alimentação > Delivery` é despesa com valor positivo e *abate* o gasto. Separar
  pelo sinal o contaria como receita.
- **O que ainda não foi decidido entra no total, e a tela diz quanto é.** Linha na
  fila de categorização ou esperando revisão tem natureza provisória. Tirá-la esconderia
  gasto real; deixá-la sem aviso daria um número errado com cara de certo. Cada
  card mostra "inclui R$ X sem decisão", com link para a revisão.

Cada categoria leva ao extrato filtrado pelo mesmo mês e `kind`, onde a linha se
corrige — e a correção muda o painel na hora.

### Transferência entre contas próprias, e as regras do titular

**A transferência para uma conta sua sai de tudo** — receita, despesa e até o bloco
de transferências — e vira uma nota: "N transferências entre suas contas não
entram em nada". No extrato ela fica oculta, com um chip para mostrar.

O desafio era reconhecê-la sem palpite, porque o outro lado costuma estar **fora
da Pluggy** (outro banco, carteira digital): não há par de lançamentos para casar.
A evidência é o documento. A Pluggy manda, em `paymentData`, o CPF e o nome de quem
pagou e de quem recebeu, e as contas do item trazem os do titular. O sync compara
os dois **em memória** e grava só um booleano, `counterparty_is_holder` — o
documento de ninguém chega ao banco, como desde a migration `0006`.

Com o flag, um passo de regras roda **antes do palpite da Pluggy** e manda a linha
para `Transferências > Transferência entre contas próprias`. O palpite sozinho não
decide isso: "Same person transfer" sem evidência vai para a revisão com a
pergunta "esta transferência foi entre contas suas?" e continua nos totais até a
resposta — esconder receita ou gasto real é o erro mais caro.

**`Pix enviado` virou despesa** (migration `0008`, o espelho da `0004`). Antes ele
era `TRANSFER`, e todo Pix sem motivo conhecido saía dos gastos calado. Agora que a
conta própria tem caminho próprio, o que sobra em `Pix enviado` é pagamento a
alguém — e a revisão pergunta "com o que foi gasto este Pix?".

**As respostas viram regras.** Na revisão ou no extrato, "sempre assim com
[trecho]" cria uma regra com o trecho que se repete (o backend sugere — de "PIX
ENVIADO 12/08 FULANO DE TAL" sobra "FULANO DE TAL"). Ela vale na hora para o que a
Pluggy tinha decidido e para o que está na fila, e o próximo Pix para a mesma pessoa
não é mais perguntado. Quem decide, nesta ordem: o que você respondeu à mão, a
evidência de conta própria, as regras e, por último, a categoria da Pluggy. Desativar uma regra em
`/regras` devolve à fila só o que ela decidiu.

### Como a categorização funciona (desde dez/2026)

**A categoria é a da Pluggy.** O modelo de machine learning deles já classifica
toda transação, e o sync grava o palpite em `pluggy_category_name`. Um de/para no
código (`PLUGGY_TO_LOCAL`, em `app/services/pluggy/category_map.py`) traduz para a
nossa taxonomia — N:1, porque a deles é mais fina em vários pontos. Não há chamada
externa nem GPU na categorização.

O que a Pluggy não sabe responder vira **pergunta** na revisão, e não palpite:

- categoria dela **sem tradução**, ou transação que ela não categorizou;
- **Pix**: ela não diz a direção nem o motivo. O sinal decide entre `Pix recebido`
  e `Pix enviado`, e a tela pergunta "de quem veio?" ou "com o que foi gasto?";
- **conta própria sem evidência** ("Same person transfer" sem o CPF do titular do
  outro lado). Transferência genérica nem entra no de/para: TRANSFER tira o valor
  de todos os totais e não é inferido por palpite.

**Ao categorizar, o `kind` é herdado da nossa categoria** — não da semântica da
Pluggy, que trata investimento como gasto. É o passo que tira o pagamento de
fatura e a aplicação em investimento do total de gastos.

Por cima de tudo isso, as **regras do titular** (ver acima) e a correção manual. A
resposta na revisão costuma virar regra, e o próximo lançamento igual não é mais
perguntado.

O que ficou da época do LLM: as decisões dele continuam no banco
(`category_source = 'LLM'`, com a confiança que ele declarava), e
`POST /categorization/reset?source=LLM` as reprocessa pela Pluggy se o titular
quiser. As medições abaixo são o registro daquela fase.

Disparo manual (o sync já encadeia a categorização sozinho):

```bash
curl -s -X POST "http://localhost:8000/categorization/run"
```

`GET /categorization/status` acompanha, e `POST /categorization/reset` devolve à
fila as decisões de uma origem (`PLUGGY` por padrão) — é o que torna barato mudar o
de/para e rodar de novo. Ele recusa `source=MANUAL`: a correção do titular é a
única medida do acerto da Pluggy, e nenhum caminho do sistema pode apagá-la.

### O que a primeira rodada real mostrou (histórico: época do LLM)

🔬 O extrato inteiro — **333 transações, `qwen3.5:9b`, ~11 minutos, zero falhas.**
Cerca de 1,6 s por transação com o modelo quente. Resultado: 237 `CATEGORIZED`,
96 `NEEDS_REVIEW`.

**O balde da Pluggy rachou, que era a aposta da fase.** Papelaria, lanchonete e
compra de renda variável estavam todos sob `Shopping` e saíram para categorias
diferentes. E as duas pernas do pagamento de fatura — a saída na conta e a entrada
no cartão, de mesmo valor — viraram `TRANSFER`: os mesmos reais deixaram de contar
como despesa de um lado e receita do outro.

**O `kind` mudou de forma:** de 272 `EXPENSE` / 61 `INCOME` / **0** `TRANSFER`
para 176 / 13 / **144**. Cento e quarenta e quatro lançamentos saíram dos totais
de receita e despesa — que é a razão de o campo existir.

**Os dois sinais de revisão pesam quase igual:** dos 96 `NEEDS_REVIEW`, **51 vêm
de discordância com a Pluggy e 45 de confiança abaixo de 0,70**.

Vale registrar que uma amostra de dez transações havia sugerido o contrário. Nela
a confiança veio `0.950` em nove respostas, e a conclusão apressada foi que o
número era constante e o limiar, decorativo. Com 333, ele se distribui — 269 em
`0.950`, mas também 27 em `0.650`, 15 em `0.450`, 3 em `0.150`, 10 em `1.000`. O
limiar dispara, e responde por quase metade da fila de revisão. Dez transações não
eram amostra.

**A comparação por raiz se pagou.** Uma compra de ingressos recebeu
`Digital services` da Pluggy (→ *Streaming e assinaturas*) e `Eventos e cultura`
do LLM: folhas diferentes, mesma raiz `Lazer`. Comparar por folha teria mandado
um acerto para a revisão.

**A receita tinha sumido, e a taxonomia era a culpada.** Na primeira passada
`Receitas` ficou com 13 lançamentos — só rendimento de investimento, **menos de 1%
do dinheiro que de fato entrou no período**. Os outros 99% estavam em
`Transferências > Pix recebido`: 34 lançamentos, com parcelas mensais de valor
idêntico e pagamentos vindos de pessoa jurídica.

O modelo não errou: `Pix recebido` nasceu sob `Transferências` na Fase 1, e
`Transferências` é `TRANSFER`. Isso embute a premissa de que **todo** Pix recebido
é dinheiro andando entre contas do próprio titular — falsa para qualquer pessoa
que receba pagamento por Pix no Brasil.

A migration `0004` moveu `Pix recebido` para `Receitas` (`INCOME`), deixando
`Transferências > Transferência entre contas próprias` para o caso legítimo. Mas
nem todo Pix é renda, e a escolha entre as duas depende de saber quem é o
remetente — coisa que só o titular sabe. Então o prompt manda o modelo **baixar a
confiança quando não houver como decidir**: a confiança é o único canal que ele
tem para fazer uma pergunta, e confiança baixa põe a transação em `NEEDS_REVIEW`
em vez de cravar um palpite.

Depois da migration, com o backlog reprocessado:

| | antes | depois |
|---|---|---|
| lançamentos em `Receitas` | 13 | **45** |
| do que entrou, quanto era receita | <1% | **~100%** |
| `INCOME` / `EXPENSE` / `TRANSFER` | 13 / 176 / 144 | 45 / 185 / 103 |
| `NEEDS_REVIEW` | 96 | 137 |

Os 32 `Pix recebido` foram **todos** para a fila de revisão, e os 15
`Transferência entre contas próprias` passaram direto — o modelo cravou onde havia
evidência (mesmo nome no remetente) e perguntou onde não havia. A fila subiu de
96 para 137 porque ele passou a perguntar mais, que é o comportamento desejado: os
137 se dividem em **70 perguntas por confiança baixa e 67 discordâncias da
Pluggy**.

⏳ **O aprendizado ainda não fecha o laço.** A resposta do titular vira
`category_source = 'MANUAL'` e sobrevive a qualquer re-sincronização, e
`category_rules` já existe com o formato fixado — mas o LLM **não vê as correções
anteriores**. Realimentá-lo é a pipeline híbrida (`regra → embedding → LLM`), que
depende da tela de revisão da Fase 4 para haver o que aprender. Hoje há zero
correções manuais no banco.

**Faltava categoria para compra de investimento** — e a rodada foi o que revelou.
"Compra de Renda Variável" caía em `Outros` porque a taxonomia só tinha `Receitas >
Rendimentos e investimentos`, que é `INCOME`. O LLM não errou: não havia para onde
ir. A migration `0003` criou a árvore `Investimentos` (renda fixa, renda variável,
fundos, criptoativos, previdência), **com `kind = TRANSFER`**.

Aplicar não é gastar e resgatar não é receber: o principal continua sendo do
titular, só muda de conta. Fosse `EXPENSE`, um mês com R$ 5.000 aplicados
apareceria como R$ 5.000 de gasto — e o resgate desses mesmos R$ 5.000, meses
depois, como receita. O mesmo dinheiro contado duas vezes é precisamente o que o
campo `kind` existe para evitar.

O **rendimento** é outra coisa e continua onde estava: juros e dividendos são
dinheiro novo, e ficam em `Receitas > Rendimentos e investimentos` (`INCOME`). Essa
distinção é a parte frágil, e a regra 4 do prompt existe só para sustentá-la — na
rodada seguinte à migration, "Compra de Renda Variável" foi para
`Investimentos > Renda variável` (`TRANSFER`) e "Valor recebido de Investimentos"
continuou em `Rendimentos e investimentos` (`INCOME`), que era exatamente o risco.

> A calibração do limiar de confiança ficou sem conclusão: o LLM foi removido em
> dez/2026, antes de haver respostas suficientes do titular para medi-la.

### O que a Fase 2 descobriu

As três incógnitas que o planejamento deixou em aberto foram medidas contra a API
real, com credenciais do tier pessoal. Os detalhes técnicos estão em
[`docs/pluggy-api.md`](docs/pluggy-api.md), marcados com 🔬; o resumo do que mudou
no produto está aqui.

**O sync lê, não atualiza.** `PATCH /items/{id}` responde
`400 "MeuPluggy item cant be updated"`: no tier pessoal não existe "buscar agora
no banco". Quem dita a frequência é a Pluggy, que coleta sozinha a cada ~24h e
anuncia a próxima em `nextAutoSyncAt` — daí a coluna
`bank_connections.next_auto_sync_at` e a tela dizer "próxima coleta às HH:MM" em
vez de prometer atualização sob demanda. O throttle de dez minutos continua
existindo, agora por um motivo mais simples: sincronizar mais que isso relê
exatamente o mesmo conteúdo.

**O sinal do cartão é invertido — e o `type` já resolvia.** A conta de depósito
reporta compra como valor negativo; o cartão reporta a mesma operação como
positivo. Era exatamente a inversão que se temia, mas ela não chega ao banco
porque a normalização decide pelo campo `type` (`DEBIT`/`CREDIT`), não pelo sinal
recebido — confirmado comparando as duas contas do mesmo item, com a grande
maioria das transações do cartão caindo como saída (estornos e o pagamento da
fatura são a exceção esperada).

**O `itemId` é digitado, e não por preguiça:** `GET /items` não permite listagem
(responde 401 sempre), então não há como o backend descobrir quais conexões
existem. `POST /connect_token` **funciona** no tier pessoal — o widget Pluggy
Connect continua viável, e ficou fora da Fase 2 por escopo, não por impedimento.

**A categorização nativa da Pluggy cobre bem, mas acerta menos do que cobre.**
Testado contra um extrato real, ela classificou todas as transações sincronizadas,
mas uma categoria genérica ("Shopping") funciona como balde — absorve compra de
investimento, recarga de transporte e qualquer coisa cuja descrição comece com
"Compra no débito", sem relação com o que de fato foi comprado. A Fase 3 tem
trabalho, e agora com régua — `pluggy_category_id` está gravado em toda transação,
e o de/para em `app/services/pluggy/category_map.py` liga a maior parte das
nossas categorias à taxonomia deles.

**Cartão de crédito: despesa na data da compra.** O pagamento da fatura entra
como `TRANSFER`, então os mesmos valores não contam duas vezes. Isso depende de
categorização: até uma transferência ser classificada, ela conta como gasto (ver
a invariante do `kind` no `CLAUDE.md`). É por isso que a tela de transações da
Fase 2 não mostra totais — seriam números errados com cara de certos.

### Limitações conhecidas da Fase 2

- **Exclusão na origem não é detectada.** A Pluggy só reporta remoção via webhook,
  que está fora do desenho. Nenhuma transação é marcada como excluída pelo sync.
- **Um worker só.** O lock que impede dois syncs simultâneos da mesma conexão vive
  na memória do processo. Com `uvicorn --workers > 1` ele deixa de valer; o upsert
  torna a corrida inofensiva, mas ela dobraria a cota consumida na Pluggy.
- **O de/para de categorias é 1:1**, porque `categories.pluggy_category_id` é uma
  coluna só. Onde a taxonomia da Pluggy é mais fina que a nossa, a categoria fica
  sem mapeamento em vez de ganhar um mapeamento parcial.
