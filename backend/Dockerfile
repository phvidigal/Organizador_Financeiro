FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Camada separada e antes do código: só invalida o cache quando as deps mudam.
# As deps de desenvolvimento entram na imagem porque a suíte roda com
# `docker compose exec backend pytest`.
#
# Instala do **lock**, com `--require-hashes`: cada pacote, inclusive os
# transitivos, tem versão e hash fixados. Um pacote trocado no índice, ou uma
# dependência que subisse de versão sozinha entre dois builds, faz a instalação
# falhar em vez de entrar em silêncio. Os `requirements*.txt` são a entrada
# editada à mão; o lock sai deles (ver o cabeçalho de `requirements.txt`).
COPY requirements-dev.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements-dev.lock

# O código real chega pelo bind mount do compose; este COPY existe para a imagem
# continuar funcionando sem o mount.
COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
