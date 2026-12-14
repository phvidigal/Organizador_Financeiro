# Hospedar fora do PC

Como deixar o app no ar com o computador desligado: um servidor que fica ligado,
o mesmo Docker Compose de casa, HTTPS e login. **Nada disto foi executado ainda**
— nenhum servidor foi contratado nem configurado. É o roteiro para quando for.

O que já está pronto no código, e o que cada peça faz:

| Peça | Onde | Por quê |
|---|---|---|
| Login de um usuário | `backend/app/core/auth.py` | Publicado, quem alcança a URL lê o extrato inteiro |
| Trava de boot | `Settings._public_access_needs_login` | Nome público sem login ou sem HTTPS não sobe |
| Proxy `/api` | `frontend/next.config.mjs` | O navegador fala só com o Next; o backend não fica exposto |
| HTTPS automático | `infra/caddy/Caddyfile` | Certificado do Let's Encrypt, renovado sozinho |
| Sobreposição de hospedagem | `docker-compose.hosting.yml` | Caddy, `restart: unless-stopped`, backend sem `--reload` |
| Coleta agendada | `backend/app/services/sync_schedule.py` | Ninguém aperta "Sincronizar" num servidor |

O que fica de fora, por decisão: criptografia em repouso e retenção (Fase 5),
vários usuários, e qualquer serviço gerenciado — o banco é o mesmo Postgres do
compose, no disco do servidor.

---

## 1. O servidor

Qualquer VPS Linux com Docker serve. O app é pequeno: **1 vCPU e 1–2 GB de RAM**
bastam (Postgres + backend + Next + Caddy, um usuário). Escolha uma região no
Brasil ou perto, por latência e pela LGPD: o extrato é dado pessoal financeiro, e
servidor no exterior é transferência internacional de dados.

Precisa de:

- um **nome** (ex.: `financas.seudominio.com.br`) com registro DNS `A` (e `AAAA`,
  se houver IPv6) apontando para o IP do servidor. O Caddy só consegue o
  certificado depois que o DNS propaga;
- **portas 80 e 443 abertas** para a internet, e nenhuma outra além do SSH.

No servidor (Ubuntu/Debian):

```bash
# Docker Engine + plugin compose, pelo repositório oficial da Docker
curl -fsSL https://get.docker.com | sh

# Firewall: SSH, HTTP e HTTPS. Mais nada.
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
```

> O Docker escreve as próprias regras de iptables e **passa por cima do ufw** para
> portas publicadas. Por isso o compose publica frontend e backend só em
> `127.0.0.1`, e o banco em lugar nenhum: o firewall não é o que os protege.
> Não remova esses prefixos.

**Servidor Arm** (a VM grátis da Oracle, ver [`oracle-a1.md`](oracle-a1.md)): nada
muda. As imagens de base (`python:3.12-slim`, `node:22-alpine`,
`postgres:16-alpine`, `caddy`) são publicadas também para arm64, o lock do Python
tem as rodas `aarch64` de tudo o que roda no Linux e o `package-lock.json` traz o
compilador do Next para arm64. O `docker compose up --build` no próprio servidor
gera as imagens para a arquitetura dele. Na Oracle, o firewall da imagem substitui
o `ufw` acima: siga o passo 5.4 de lá.

SSH só com chave, sem senha (`PasswordAuthentication no` em
`/etc/ssh/sshd_config`), e atualizações automáticas de segurança
(`unattended-upgrades`) ligadas.

## 2. O código e o `.env`

```bash
git clone https://github.com/phvidigal/Organizador_Financeiro.git
cd Organizador_Financeiro
cp .env.example .env
chmod 600 .env
```

No `.env`, além do que o `.env.example` já pede (senhas do banco **novas e
longas**, credenciais da Pluggy):

```bash
COMPOSE_FILE=docker-compose.yml:docker-compose.hosting.yml

PUBLIC_HOSTS=financas.seudominio.com.br
SESSION_COOKIE_SECURE=true
AUTH_SECRET_KEY=          # ver abaixo
AUTH_PASSWORD_HASH=       # ver abaixo

# Relê as conexões na Pluggy a cada 6 h. Ela coleta do banco a cada ~24 h;
# mais que isso só repete o mesmo conteúdo.
SYNC_INTERVAL_HOURS=6
```

`AUTH_SECRET_KEY` — assina os cookies de sessão:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

`AUTH_PASSWORD_HASH` — gerado pela imagem do backend (o script não lê o `.env`,
então roda mesmo com o hash ainda vazio):

```bash
docker compose run --rm --no-deps backend python -m app.scripts.hash_password
```

Pede a senha duas vezes, sem eco, e imprime só o hash. **Use uma frase longa**
(o mínimo é 12 caracteres): o login fica exposto à internet, e a única defesa
contra tentativa e erro é a trava de 10 falhas a cada 15 minutos. O hash tem `:`
como separador, e não `$`, justamente para sobreviver à interpolação do `.env`.

Se faltar algo, o backend **não sobe** e diz o quê — `docker compose logs backend`.

## 3. Os dados de casa

O servidor começa vazio. Para levar o histórico (transações, revisões, regras),
na **máquina do app**:

```bash
docker compose exec -T db pg_dump -U postgres -Fc finance > finance.dump
```

Copie `finance.dump` para o servidor (`scp`) e lá, **antes** do primeiro `up`
completo:

```bash
docker compose up -d db
docker compose exec -T db pg_restore -U postgres -d finance --clean --if-exists < finance.dump
```

O `--clean` derruba o que o `initdb` criou e recria a partir do dump, inclusive
os `GRANT` ao `app_user` — que o script de init já criou, com a senha do `.env`
**do servidor**. Depois do restore, apague o dump das duas máquinas: é o extrato
inteiro num arquivo solto.

Sem histórico para levar, pule esta seção: as migrations criam o banco do zero.

## 4. Subir

```bash
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

Conferir:

```bash
docker compose ps                       # quatro serviços: db, backend, frontend, caddy
docker compose logs caddy | grep -i certificate   # "certificate obtained successfully"
docker compose logs backend | grep -i coleta      # "coleta agendada a cada 6:00:00"
```

Abra `https://financas.seudominio.com.br`: tem de cair em `/login`. Entre, confira
o painel, e em **Conexões** dispare um sync para ver a Pluggy respondendo do
servidor.

`http://` redireciona para `https://` sozinho, e o navegador passa a recusar
`http://` para esse nome por um ano (HSTS).

## 5. Backup

O banco está num volume Docker no disco do servidor; se o disco for, vai junto.
Um dump diário, guardado **fora** do servidor:

```bash
# /etc/cron.d/organizador-backup — todo dia às 4h
0 4 * * * root cd /caminho/Organizador_Financeiro && docker compose exec -T db pg_dump -U postgres -Fc finance > /var/backups/finance-$(date +\%u).dump
```

Guarda sete dias em rotação (`%u` = dia da semana). Copiar para fora (outro
provedor, ou o próprio PC quando ligado) é o passo que de fato protege — e o
arquivo é o extrato inteiro: cifre antes de mandar para qualquer lugar
(`gpg --symmetric`). O restore é o da seção 3.

## 6. Atualizar

```bash
git pull
docker compose up -d --build
docker compose exec backend alembic upgrade head
```

E conferir `docs/pendencias-no-host.md`: o que está lá vale para o servidor
também.

## Operação

- **Trocar a senha**: gere outro hash, troque no `.env`,
  `docker compose up -d --force-recreate backend`. Toda sessão aberta cai — é
  também o jeito de **revogar** um cookie que vazou. Trocar `AUTH_SECRET_KEY`
  tem o mesmo efeito.
- **Sair** (botão na barra) apaga o cookie deste navegador, mas não revoga uma
  cópia. A sessão vale 7 dias (`SESSION_TTL_HOURS`).
- **Travou o login** depois de errar a senha 10 vezes: espere 15 minutos, ou
  reinicie o backend (a trava é em memória). Quem já tinha sessão continua
  usando o app normalmente.
- **`/docs` e `curl` na API**: só de dentro do servidor (`127.0.0.1:8000`), e
  com login ligado pedem o cookie. Para um `curl` autenticado:

  ```bash
  curl -c /tmp/c -X POST localhost:8000/auth/login -H 'Content-Type: application/json' \
       -d '{"password": "..."}'
  curl -b /tmp/c localhost:8000/categorization/status
  ```

  (A senha fica no histórico do shell; prefira `read -s` para pô-la numa
  variável.)
- **Voltar a ser só local**: esvazie `PUBLIC_HOSTS` e tire o `COMPOSE_FILE`.
  Com `AUTH_*` preenchidos, o login continua valendo mesmo em casa.

## Limites conhecidos

- **Revogação** só por troca de senha ou de segredo (não há tabela de sessões).
- **A trava de tentativas é global**, não por IP: atrás do Caddy, todo request
  chega do mesmo endereço, e confiar em `X-Forwarded-For` deixaria o atacante
  escolher o próprio IP. Alguém tentando senhas trava também o titular — só no
  login.
- **Um processo do backend.** O lock do sync, o agendamento e a trava de login
  são em memória. Com `--workers > 1` eles se multiplicariam; não suba workers.
- **Sem criptografia em repouso** além da do disco do provedor (Fase 5).
