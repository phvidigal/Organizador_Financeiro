# Pendências na máquina do app

O código é escrito numa máquina de desenvolvimento, com dados sintéticos, que não
alcança a máquina onde o app de fato roda — Docker Desktop e o banco com o extrato
real. Tudo o que só pode ser executado **lá** entra aqui, em
ordem, com o motivo.

Item novo vai no fim. Feito, sai da lista (o histórico fica no git).

---

## 1. Atualização do Next para 15.5.28

**Quando:** depois do merge do PR #3 no `master`.

```bash
git checkout master && git pull
docker compose up -d --build --renew-anon-volumes frontend
```

O `--renew-anon-volumes` não é opcional. O `docker-compose.yml` monta
`/app/node_modules` como volume anônimo, e o compose reaproveita esse volume ao
recriar o container: sem a flag, a imagem nova sobe com os módulos antigos e o
frontend continua no 15.1.3, sem erro nenhum.

Conferir:

```bash
docker compose exec frontend npx next --version
```

Tem de responder `15.5.28`. Depois, abrir <http://localhost:3000> e confirmar que
o hot reload ainda dispara ao editar um arquivo — no Docker Desktop do Windows
ele depende do polling do webpack, que não pôde ser testado na nuvem.

## 2. Números da fila de revisão (informativo)

**Quando:** a qualquer momento. Não bloqueia nada.

```bash
docker compose exec db psql -U postgres -d finance \
  -c "SELECT categorization_status, count(*) FROM transactions WHERE deleted_at IS NULL GROUP BY 1;" \
  -c "SELECT count(*) AS revisoes, count(*) FILTER (WHERE previous_category_id = new_category_id) AS confirmou_llm FROM categorization_reviews;"
```

Responde quanto da fila de `NEEDS_REVIEW` já foi respondido e quantas respostas
existem para calibrar `LOW_CONFIDENCE = 0.70`. Em agosto eram 137 na fila e zero
respostas.

## 3. Painel (`/painel`)

**Quando:** junto com o item 1 — o painel está no mesmo PR #3. Sem migration e
sem dependência nova; o comando do item 1 já recria o frontend, falta o backend:

```bash
docker compose restart backend
```

O `restart` é por garantia: o código chega por bind mount do Windows, e o
`--reload` do uvicorn não é garantido de perceber arquivo novo por ali.

**Conferir com o extrato real** — é a parte que a nuvem não alcança; lá o painel
só foi visto com dados sintéticos:

1. Abrir <http://localhost:3000/painel> e ir até um mês fechado (agosto).
2. Comparar **Despesas** com o extrato e a fatura do mês. Duas diferenças são
   esperadas: o pagamento da fatura fica fora (é `TRANSFER`), e a compra no cartão
   conta na data da compra, não na do pagamento.
3. Ler o aviso de "sem decisão": é quanto do total ainda é palpite. Respondê-lo é
   a fila de `/revisao`.
4. Se aparecer o aviso de outra moeda, anotar quantos lançamentos são — decide se
   vale converter em vez de deixar fora.
5. Opcional, para fechar a questão do índice com o volume real:

   ```bash
   docker compose exec db psql -U postgres -d finance -c "EXPLAIN ANALYZE SELECT kind, category_id, categorization_status, sum(amount), count(*) FROM transactions WHERE tenant_id = '00000000-0000-0000-0000-000000000001' AND deleted_at IS NULL AND date BETWEEN '2026-08-01' AND '2026-08-31' GROUP BY 1, 2, 3;"
   ```

   O `postgres` é owner e ignora o RLS, por isso o `tenant_id` explícito. Com
   dado sintético deu 0,7 ms; qualquer coisa abaixo de alguns milissegundos
   confirma que não há índice a criar.

O que divergir no passo 2 é o que precisa voltar para a próxima sessão.

## 4. Ajustes de segurança

**Quando:** junto com os itens 1 e 3 — também no PR #3. Este comando cobre os
dois; feito ele, o `up` do item 1 e o `restart` do item 3 são dispensáveis.

```bash
git checkout master && git pull
docker compose up -d --build --renew-anon-volumes
docker compose exec backend alembic upgrade head
```

- O `--build` reconstrói o backend (FastAPI, Starlette e cryptography subiram de
  versão) e o frontend (Next 15.5.28), e recria os três containers com as portas
  novas, presas em `127.0.0.1`. O `--renew-anon-volumes` é o do item 1; o banco
  usa volume nomeado (`pgdata`) e não é tocado.
- A migration `0006` tira nome, CPF/CNPJ e conta de terceiros do `raw_payload` já
  gravado. É **irreversível**, de propósito.
- Se o `up` parar em `ports are not available: ... 127.0.0.1:5432 ... forbidden
  by its access permissions`, o código ainda é o anterior a esta correção: o banco
  deixou de publicar porta no host. `git pull` de novo e repita.

**Conferir que nada mais escuta na rede** (PowerShell ou cmd):

```bash
netstat -ano | findstr ":3000 :8000 :5432 :11434"
```

Toda linha `LISTENING` da 3000 e da 8000 tem de mostrar `127.0.0.1`. A 5432 não
deve aparecer: o banco não é mais publicado no host — se aparecer, é outro
programa do Windows (um Postgres instalado à parte, por exemplo). Se a do `11434` (Ollama)
mostrar `0.0.0.0`, ele está aberto para a rede: é configuração do Ollama no
Windows (`OLLAMA_HOST`), fora deste repositório. Desde o item 7 o app não usa mais
o Ollama — dá para simplesmente desinstalá-lo.

**Recomendado — trocar as senhas do banco.** O banco já não tem porta no host,
mas o `postgres` é superusuário e a senha padrão é a do exemplo. O volume já
existe, então trocar no `.env` não basta:

```bash
docker compose exec db psql -U postgres -c "ALTER ROLE postgres PASSWORD 'nova-senha-forte'"
docker compose exec db psql -U postgres -c "ALTER ROLE app_user PASSWORD 'outra-senha-forte'"
```

Depois, as mesmas senhas no `.env` (`POSTGRES_PASSWORD`, `APP_DB_PASSWORD` e a
dentro de `DATABASE_URL`) e `docker compose up -d --force-recreate backend`.

**Opcional — tirar o dado antigo do disco.** O `UPDATE` da migration deixa as
versões antigas das linhas no arquivo do Postgres até serem reaproveitadas:

```bash
docker compose exec db psql -U postgres -d finance -c "VACUUM FULL transactions"
```

Trava a tabela por alguns segundos; com o app parado, é imperceptível.

**Fora do código:** o repositório no GitHub é **público**. Não há segredo nem
valor nele, mas os docs descrevem o perfil do extrato real (quantidade de
lançamentos, parcelas vindas de pessoa jurídica, aplicações em renda variável).
Torná-lo privado é Settings → General → Danger Zone → Change visibility.

## 5. Conta própria por evidência, Pix enviado como despesa e regras

**Quando:** depois do merge do branch `melhorias-transferencias`. Se os itens 1, 3
e 4 ainda não foram feitos, este comando cobre os três:

```bash
git checkout master && git pull
docker compose up -d --build --renew-anon-volumes
docker compose exec backend alembic upgrade head
```

- A `0007` cria `transactions.counterparty_is_holder` e `category_rule_id`.
- A `0008` move `Pix enviado` para `Outros` como despesa. Decisão do LLM nessa
  categoria **volta para a fila** — de propósito: o rótulo mudou de significado.

**Sync completo, para calcular a contraparte do histórico.** A `0006` apagou o
`paymentData` antigo, então só uma releitura da Pluggy preenche o flag. O `id` da
conexão (não é o `itemId` da Pluggy) sai de:

```bash
curl -s http://localhost:8000/connections | python -m json.tool | grep -E '"(id|pluggy_item_id)"'
```

```bash
curl -s -X POST "http://localhost:8000/connections/<id>/sync?full=true&force=true"
```

O sync encadeia a categorização: primeiro o passo de regras (conta própria, sem
GPU), depois o Ollama para o que voltou à fila pela `0008`.

**Conferir que a detecção tem com o que trabalhar** — é a parte que a máquina de
desenvolvimento não alcança, porque não sabe se o MeuPluggy de fato manda o CPF do
titular e o de quem pagou/recebeu. Ligue o diagnóstico no `.env`
(`ENABLE_PLUGGY_DIAGNOSTICS=true`, depois `docker compose up -d --force-recreate
backend`) e:

```bash
curl -s "http://localhost:8000/pluggy/diagnostics?item_id=<itemId>" | python -m json.tool | grep -A4 -E '"titular"|"contraparte"'
```

- `titular.documentos` tem de ser **1** (o seu CPF). Se for 0, as contas não trazem
  `taxNumber` — anote e traga para a próxima sessão: a alternativa é o produto
  `IDENTITY` da Pluggy.
- Em cada conta, `contraparte.titular` deve ser maior que zero se houver Pix entre
  contas suas na primeira página; `sem_dado` alto quer dizer que a Pluggy não
  mandou `paymentData`.

Desligue o diagnóstico de novo depois.

**Números** (o mesmo `psql` dos itens anteriores):

```bash
docker compose exec db psql -U postgres -d finance \
  -c "SELECT counterparty_is_holder, count(*) FROM transactions WHERE deleted_at IS NULL GROUP BY 1;" \
  -c "SELECT c.name, t.category_source, count(*), sum(t.amount) FROM transactions t JOIN categories c ON c.id = t.category_id WHERE c.name IN ('Transferência entre contas próprias', 'Pix enviado') GROUP BY 1, 2 ORDER BY 1, 2;" \
  -c "SELECT count(*) AS pix_enviado_manual FROM transactions t JOIN categories c ON c.id = t.category_id WHERE c.name = 'Pix enviado' AND t.category_source = 'MANUAL';"
```

- A primeira diz quanto do extrato tem evidência (`t`), não tem (`f`) ou não veio
  com dado (vazio).
- A segunda: `RULE` em conta própria é o que a evidência decidiu.
- A terceira: correções suas que estavam em `Pix enviado` e herdaram `EXPENSE` na
  `0008`. Se alguma era transferência para conta sua, responda de novo no extrato.

**Conferir no painel** (agosto): as transferências entre contas suas aparecem só
na nota de "Fora dos totais"; Receitas não deve mais ter o Pix que você mandou para
si mesmo. A fila de `/revisao` vai ter os `Pix enviado` com a pergunta "com o que
foi gasto?" — marque "sempre assim com [trecho]" nos que se repetem.

## 6. Acabamento da Fase 4: frontend em produção, extrato, tendência e calibração

**Quando:** depois do merge do branch `fase-4-acabamento`. Ele já contém
`melhorias-transferencias` e o PR #5; se os itens 1, 3, 4 e 5 ainda não foram
feitos, este comando cobre os quatro:

```bash
git checkout master && git pull
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

- **Sem migration nova nesta etapa.** O `upgrade head` só faz diferença para quem
  pulou o item 5.
- **O frontend passa a subir como build de produção** (`next build` + servidor
  standalone): sem `next dev`, sem polling de arquivo, páginas já compiladas.
  Medido na máquina de desenvolvimento: ~0,3 s por página e ~90 MB de memória. A
  primeira build leva cerca de um minuto.
- Daqui em diante, **mudança de frontend só chega com**
  `docker compose up -d --build frontend` — não há hot reload nesta máquina, e a
  conferência de hot reload do item 1 deixa de valer.
- **Não ponha `COMPOSE_FILE` no `.env` desta máquina.** É ele que liga o modo de
  desenvolvimento (`docker-compose.dev.yml`).

**Conferir:**

1. `docker compose logs --tail 5 frontend` mostra `Ready in ...ms`, e não
   `next dev`.
2. **Painel, gráfico "Últimos 6 meses".** Passar o mouse numa coluna mostra
   receitas, despesas e resultado; clicar abre aquele mês. O mês de agosto no
   gráfico tem de bater com os cards de agosto — os dois saem da mesma soma, e uma
   diferença é bug.
3. **Extrato → "Exportar CSV".** Baixa `transacoes-AAAA-MM-DD.csv`. Abrir no Excel:
   colunas separadas, acentos certos, valores como número (vírgula decimal).
4. ~~Revisão → "Quanto o LLM acerta"~~ — saiu com o item 7 (o LLM foi removido).
5. **Revisão → "Categorizar N na fila"** aparece quando há linha `PENDING`. Ele
   processa e a tela se atualiza sozinha ao fim.
6. Se o consentimento de alguma conexão vence em menos de 30 dias, o aviso aparece
   no topo de todas as telas.
7. O `netstat` do item 4 continua valendo: a 3000 só em `127.0.0.1`.

## 7. Categorização pela Pluggy no lugar do LLM

**Quando:** depois do merge do PR que remove o Ollama. Cobre os itens 1 a 6 se
algum ainda não foi feito. **Sem migration nova.**

```bash
git checkout master && git pull
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

O que muda no uso:

- **O Ollama não é mais necessário.** O app não chama nada fora da Pluggy. Onde os
  itens 5 e 6 falam em Ollama, calibração ou `LOW_CONFIDENCE`, isso deixou de
  existir. O Ollama pode ser desinstalado.
- **A categoria passa a ser a da Pluggy**, traduzida pelo de/para. O que ela não
  sabe responder vai para `/revisao` com uma pergunta: categoria sem tradução, Pix
  (de quem veio? com o que foi gasto?) e conta própria sem evidência. **A fila deve
  crescer no começo** e encolher conforme você marca "sempre assim com [trecho]".
- **O histórico do LLM fica como está.** As linhas que ele já decidiu continuam
  valendo. Opcional, se quiser tudo pela Pluggy:

  ```bash
  curl -s -X POST "http://localhost:8000/categorization/reset?source=LLM"
  curl -s -X POST "http://localhost:8000/categorization/run"
  ```

  Não toca no que você corrigiu à mão (`MANUAL`) nem nas regras.

**Fechar o de/para** — é a parte que só o dado real responde:

```bash
curl -s -X POST "http://localhost:8000/categories/pluggy-map"
```

A resposta lista em `unmatched_pluggy` as categorias da Pluggy que ainda não têm
tradução — transação nelas vai para a revisão. **Mande essa lista de volta** para a
próxima sessão completar `PLUGGY_TO_LOCAL`. `conflicts` deve vir vazio; se não
vier, a taxonomia daqui difere do seed.

**Conferir:**

1. `/revisao` mostra a pergunta de cada linha e o "Pluggy: …" cru ao lado.
2. `/painel` de agosto: o pagamento de fatura continua fora dos gastos (a Pluggy
   manda "Credit card payment", que vira TRANSFER).
3. `/diagnostico` mostra só backend e banco.


## 8. Next 15.5.29, dependências do Python travadas e CSP

**Quando:** junto com o item 7 — está no mesmo PR. O `up -d --build` de lá já
cobre: o backend passa a instalar de `backend/requirements-dev.lock`, com hash
conferido, e o frontend sobe com o Next 15.5.29 e uma Content-Security-Policy.

**Conferir:**

1. `docker compose logs backend | tail` sem erro de `pip` no build. Se o build
   reclamar de hash, o lock está desatualizado em relação aos `requirements` — é
   o mesmo que a CI barra; regere com o comando do cabeçalho do lock.
2. Abrir cada tela com o console do navegador aberto (F12): nenhuma linha
   `Content Security Policy`/`Refused to …`. O que a CSP bloqueasse ali seria a
   hidratação — botões que não respondem, editor que não abre.
3. Na máquina de desenvolvimento, `next dev` também carrega a CSP (com
   `unsafe-eval`, que o hot reload exige); conferir que ele continua recarregando.

## 9. Login, proxy `/api` e coleta agendada

**Quando:** junto com os itens 7 e 8 — mesmo PR. O `up -d --build` de lá cobre.
**Sem migration nova.** Nada muda no uso em casa: o login vem **desligado**.

O que muda por baixo:

- **O navegador não fala mais com `localhost:8000`.** As telas chamam `/api/...`
  no próprio `localhost:3000`, e o Next repassa ao backend. A porta 8000 continua
  aberta em `127.0.0.1` para `curl` e `/docs`. `NEXT_PUBLIC_API_URL` saiu: se
  estiver no `.env`, pode apagar (é ignorada).
- **`/login`** existe, mas com o login desligado só diz isso.

**Conferir:**

1. Abrir <http://localhost:3000>, corrigir uma categoria em `/revisao` e
   disparar um sync em `/conexoes`: é o caminho novo (`/api`) gravando.
2. Exportar o CSV em `/transacoes` — também passa pelo `/api` agora.
3. Opcional, para ver o login funcionando em casa antes de hospedar: gere o hash
   (`docker compose exec backend python -m app.scripts.hash_password`), ponha
   `AUTH_PASSWORD_HASH` e `AUTH_SECRET_KEY` no `.env`,
   `docker compose up -d --force-recreate backend`, e o app passa a pedir senha.
   Para desligar, apague as duas e recrie de novo.

Hospedar fora do PC é outro roteiro, sem pressa: [`docs/deploy.md`](deploy.md).

## 10. Banco no Supabase (etapas 1 e 2)

**Quando:** só se for migrar o banco para o Supabase. Sem pressa, e sem efeito em
quem não for: a migration `0009` roda no Postgres do PC também, e só cria a coluna
`users.auth_user_id`, os roles `anon` e `authenticated` (sem login) e as
permissões que eles **não** têm.

```bash
docker compose up -d --build backend
docker compose exec backend alembic upgrade head
docker compose exec backend pytest -q
```

O roteiro da migração — projeto novo, `app_user`, URLs do pooler, importar os
dados, login com MFA — está em [`docs/supabase.md`](supabase.md), na ordem.
