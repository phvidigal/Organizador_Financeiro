# Banco no Supabase

O objetivo é abrir o app no celular, fora de casa, com o PC desligado:

- **o banco** fica no Supabase, grátis;
- **as telas** ficam no Netlify e leem o banco direto, com o login do Supabase;
- **o backend** continua no PC e faz o que só ele pode fazer: falar com a Pluggy,
  categorizar e aplicar as regras. Quando o PC liga, ele sincroniza; quando
  desliga, o app mostra os dados até a última sincronização.

O plano tem cinco etapas. Este documento cobre as duas primeiras, que já estão no
código:

1. **o banco no Supabase**, com o backend do PC conectado a ele;
2. **as permissões do navegador** trancadas e testadas.

As etapas 3 a 5 ainda não foram feitas: escrita pelo navegador por função no
banco, telas no supabase-js e publicação no Netlify. Até lá, o app continua sendo
aberto pelo PC, como hoje. A diferença é que os dados ficam no Supabase.

## O que já está pronto no código

- **Migration `0009`**, que muda o que o navegador pode fazer no banco:
  - cria `users.auth_user_id`, que liga o login do Supabase a um usuário do app;
  - o role `anon` não lê nada;
  - o role `authenticated` só lê cinco tabelas (`accounts`, `bank_connections`,
    `categories`, `category_rules`, `transactions`), e só as linhas do tenant
    ligado ao próprio login;
  - nenhuma escrita é permitida pelo navegador;
  - tabela criada depois nasce fechada para o navegador.
- **O mesmo schema vale fora do Supabase.** No Postgres do PC e na CI, a migration
  cria uma imitação mínima dos roles e da função `auth.uid()`.
  - Os testes em `backend/tests/test_browser_access.py` rodam com os mesmos roles
    que a API do Supabase usa.
  - O backend continua como `app_user`, coberto por `test_rls.py`.
- **Conexão pelo pooler.** Com `DATABASE_TRANSACTION_POOLER=true`, o backend
  funciona atrás do pooler do Supabase em modo transação (porta 6543).
  - Conferido aqui com um PgBouncer equivalente: a suíte inteira passou por ele.
  - Num teste com 240 transações concorrentes, a configuração antiga deu mais de
    cem erros; a nova, nenhum.
- **`docker-compose.supabase.yml`** troca o banco do backend pelo do Supabase
  sem mexer no resto. O Postgres local continua subindo, como cópia de segurança,
  e os testes continuam rodando nele.

## O que falta, na ordem

Tudo isto é com você: criar conta e projeto é decisão sua, e as senhas nunca
passam pelo chat.

### 1. Projeto novo no Supabase

- *New project*, **separado** do projeto do fidelidade. Um erro de permissão num
  app não pode abrir os dados bancários.
- Região **South America (São Paulo)**.
- Plano Free.
- Guarde a senha do banco num gerenciador de senhas.

### 2. O role do backend

Em *SQL Editor*, **antes** das migrations. A migration só concede as tabelas a
um `app_user` que já exista:

```sql
CREATE ROLE app_user LOGIN NOINHERIT PASSWORD 'uma-senha-longa-e-so-dele';
GRANT USAGE ON SCHEMA public TO app_user;
```

Ele não pode ser dono de nada: é o que faz o RLS valer para ele. O backend confere
isso ao subir e se recusa a ligar se estiver errado.

### 3. As duas URLs no `.env` do PC

Em *Connect* → *Connection string*, copie o **host do pooler**, por exemplo
`aws-0-sa-east-1.pooler.supabase.com`, e o **ref do projeto**, que é o trecho
depois de `postgres.` no usuário. Senha com caractere especial vai codificada
(`%40` para `@`, `%23` para `#`).

```bash
# o app: app_user, modo transação (6543)
SUPABASE_DATABASE_URL=postgresql+asyncpg://app_user.REF:SENHA_DO_APP_USER@HOST:6543/postgres?ssl=require
# as migrations: postgres, modo sessão (5432)
SUPABASE_ALEMBIC_DATABASE_URL=postgresql+psycopg://postgres.REF:SENHA_DO_BANCO@HOST:5432/postgres?sslmode=require
COMPOSE_FILE=docker-compose.yml:docker-compose.supabase.yml
```

No Windows, o separador do `COMPOSE_FILE` é `;`. Se já houver outro arquivo
nele, acrescente este no fim.

Por que duas URLs:

- **as migrations vão pelo modo sessão**, porque criam funções e mudam
  permissões, e não podem ser repartidas entre conexões;
- **a conexão direta do Supabase não serve aqui:** [Provável] no plano grátis ela
  só tem IPv6.

### 4. Aplicar as migrations

```bash
docker compose up -d --force-recreate backend
docker compose exec backend alembic upgrade head
```

O banco do Supabase fica com o schema e com a taxonomia de categorias.

### 5. Trazer os dados do PC

[Provável] Ainda não ensaiado contra um projeto real. Rode com o PC ainda
apontando os dados para o banco local: o `db` do compose continua de pé.

```bash
# Exporta só os dados (o schema já veio das migrations)
docker compose exec -T db pg_dump -U postgres -d finance --data-only \
  --exclude-table=alembic_version > dados.sql

# Apaga o que as migrations semearam (o tenant padrão e as categorias, que vêm de
# novo no dump) e importa sem checar FK no meio do caminho (`categories` aponta
# para si mesma)
docker compose exec -T db psql "SUPABASE_ALEMBIC_DATABASE_URL_SEM_+psycopg" \
  -v ON_ERROR_STOP=1 -1 \
  -c "TRUNCATE tenants CASCADE" \
  -c "SET session_replication_role = replica" \
  -f - < dados.sql
```

Para o `psql`, a URL é a mesma de `SUPABASE_ALEMBIC_DATABASE_URL` trocando
`postgresql+psycopg://` por `postgresql://`. O `-1` faz tudo numa transação só:
se algo falhar, nada fica pela metade.

[Chutando] Se o Supabase recusar o `session_replication_role`, o caminho é
importar tabela a tabela, na ordem das FKs: me peça.

**Apague o `dados.sql` depois.** É o extrato inteiro em texto puro.

Confira: as contagens de `transactions`, `categories` e `category_rules` têm de
bater nos dois bancos.

```sql
SELECT count(*) FROM transactions;
```

### 6. Login do Supabase

Em *Authentication*:

- **Desligue o cadastro:** *Sign In / Providers* → *Allow new users to sign up* →
  off. Sem isso, qualquer pessoa cria uma conta no seu projeto. Ela não veria
  nada, porque sem `auth_user_id` o tenant é vazio, mas é uma porta a menos.
- **Crie o seu usuário:** *Users* → *Add user* → e-mail e senha, *Auto confirm*.
  Copie o **UID**.
- **Ligue o MFA (TOTP)** em *Multi-Factor*. [Provável] Está no plano grátis.
- Ligue também o MFA **na sua conta do Supabase** (o painel). Quem entra no
  painel lê o banco sem passar por nada disto.

Ligue o UID ao tenant, no *SQL Editor*:

```sql
INSERT INTO users (tenant_id, email, auth_user_id)
VALUES ('00000000-0000-0000-0000-000000000001', 'seu-email', 'UID-COPIADO')
ON CONFLICT ((lower(email))) DO UPDATE SET auth_user_id = excluded.auth_user_id;
```

### 7. Conferir

- `docker compose logs backend` mostra `RLS verificado: role 'app_user'...`.
- O app em `localhost:3000` mostra os mesmos números de antes.
- Um sync em `/conexoes` grava no Supabase: a última sincronização muda no painel
  da tabela `bank_connections`.

## Limites do plano grátis

Todos estes são [Provável] e precisam ser medidos com o projeto real.

- **Pausa depois de cerca de 7 dias sem atividade.** Despausar é manual, no
  painel. A coleta agendada do backend talvez conte como atividade; isso precisa
  ser medido.
- **500 MB de banco.** Sobra para anos de extrato.
- **Sem backup automático.** Com o PC ligado, faça `pg_dump` do Supabase de vez
  em quando, como em [`deploy.md`](deploy.md) §5, trocando o host pelo
  `SUPABASE_ALEMBIC_DATABASE_URL`.

## O que não fazer

- **Não conceda tabela ao `anon` nem ao `authenticated`** pelo painel do Supabase
  (*Table editor* → *Policies*, ou um `GRANT` no SQL Editor). A barreira do
  navegador é só a migration `0009`, e o teste dela não vê o que for feito à mão
  no projeto.
- **Não ponha a chave `service_role` em lugar nenhum do frontend.** Ela ignora o
  RLS. O backend não precisa dela: entra como `app_user`.
- **Não aponte `SUPABASE_DATABASE_URL` para o `postgres`.** O backend se recusa a
  subir, e é de propósito: como dono das tabelas, o RLS não o alcança.
