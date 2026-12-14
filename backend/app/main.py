"""Ponto de entrada da API."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.deps import close_pluggy_client, pluggy_client
from app.api.v1.connections import chain_categorization
from app.api.v1.router import api_router
from app.core.auth import AuthMiddleware, signing_key
from app.core.config import Settings, get_settings
from app.core.db import engine
from app.core.rls_guard import assert_rls_enforced
from app.core.security import OriginCheckMiddleware
from app.services.categorization.runner import shutdown_categorization_tasks
from app.services.pluggy.runner import shutdown_sync_tasks
from app.services.sync_schedule import start_sync_schedule, stop_sync_schedule

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Verificação de isolamento antes de aceitar o primeiro request. Se o role da
    # conexão puder ignorar as policies, o processo morre aqui — ver o cabeçalho
    # de app/core/rls_guard.py.
    await assert_rls_enforced(engine)

    settings = get_settings()
    if settings.sync_interval_hours > 0:
        if settings.pluggy_client_id and settings.pluggy_client_secret:
            start_sync_schedule(
                interval=timedelta(hours=settings.sync_interval_hours),
                client_factory=pluggy_client,
                on_success=chain_categorization,
            )
        else:
            logger.warning(
                "SYNC_INTERVAL_HOURS ligado sem credenciais da Pluggy: coleta agendada "
                "desligada"
            )

    yield

    # Ordem importa: cancelar as tasks antes de fechar os clientes HTTP e o pool do
    # banco, senão uma task viva encontraria os dois já fechados.
    #
    # O agendamento primeiro porque ele dispara syncs; o sync antes da
    # categorização porque ele a agenda ao terminar: cancelar na ordem inversa
    # deixaria um job recém-criado sem ninguém para cancelá-lo.
    await stop_sync_schedule()
    await shutdown_sync_tasks()
    await shutdown_categorization_tasks()
    await close_pluggy_client()

    # Fecha o pool no shutdown; sem isso o --reload deixa conexões penduradas no
    # Postgres a cada reinício até estourar o max_connections.
    await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    """`settings` explícito é para teste: vale para os middlewares e, por
    dependency, para as rotas que leem `get_settings`."""
    explicit = settings is not None
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level)

    app = FastAPI(
        title="Organizador Financeiro",
        version="0.1.0",
        lifespan=lifespan,
    )

    # A última registrada é a mais externa. Ordem de execução, portanto: Host,
    # CORS, Origin, sessão. O Host vem primeiro para que um request de DNS
    # rebinding não chegue nem ao CORS; a sessão por último para que o 401 saia com
    # os cabeçalhos do CORS e o preflight nunca chegue a ela. Ver
    # `app/core/security.py` e `app/core/auth.py`.
    app.add_middleware(
        AuthMiddleware,
        key=(
            signing_key(settings.auth_secret_key, settings.auth_password_hash)
            if settings.auth_secret_key and settings.auth_password_hash
            else None
        ),
    )
    app.add_middleware(OriginCheckMiddleware, allowed_origins=settings.trusted_origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.trusted_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)

    if explicit:
        app.dependency_overrides[get_settings] = lambda: settings

    app.include_router(api_router)
    return app


app = create_app()
