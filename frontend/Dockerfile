# Duas imagens finais a partir do mesmo arquivo:
#
# * `prod` (padrão do compose) — `next build` + servidor standalone. É o que roda na
#   máquina de uso: páginas já compiladas, sem watcher de arquivos e sem o
#   `node_modules` inteiro na imagem.
# * `dev` — `next dev` com hot reload, para a máquina de desenvolvimento. O
#   `docker-compose.dev.yml` escolhe este alvo e monta o código por bind mount.

FROM node:22-alpine AS deps
WORKDIR /app
# Camada de dependências separada do código: só reinstala quando o manifesto muda.
# `npm ci` e não `npm install`: instala exatamente as versões do lock, então o
# build é reprodutível e não muda sozinho entre uma máquina e outra.
COPY package.json package-lock.json ./
RUN npm ci
ENV NEXT_TELEMETRY_DISABLED=1

# --- desenvolvimento ----------------------------------------------------------
FROM deps AS dev
COPY . .
EXPOSE 3000
CMD ["npm", "run", "dev"]

# --- build ----------------------------------------------------------------------
FROM deps AS build
COPY . .
# `NEXT_PUBLIC_*` é embutido no bundle **no build**, não lido em runtime: trocar a
# URL da API exige rebuild. Nunca ponha segredo aqui — vai para o navegador.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL}
RUN npm run build

# --- produção -------------------------------------------------------------------
FROM node:22-alpine AS prod
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
# O standalone traz só o que o servidor importa (um `node_modules` mínimo e o
# `server.js`); os estáticos vêm à parte, como o Next documenta.
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
USER node
EXPOSE 3000
CMD ["node", "server.js"]
