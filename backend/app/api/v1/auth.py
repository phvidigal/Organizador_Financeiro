"""Entrar, sair e saber se há sessão. Ver `app/core/auth.py`.

As três rotas estão em `PUBLIC_PATHS`: respondem sem sessão. O resto da API passa
pelo `AuthMiddleware`.
"""

import asyncio
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app.core.auth import (
    MAX_PASSWORD_LENGTH,
    SESSION_COOKIE,
    LoginThrottle,
    current_session,
    issue_session,
    login_throttle,
    signing_key,
    verify_password,
)
from app.core.config import Settings, get_settings
from app.core.tenancy import DEFAULT_TENANT_ID

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    # Teto no tamanho: o scrypt processa o que vier, e um corpo de megabytes
    # custaria CPU antes de a senha ser recusada.
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class SessionRead(BaseModel):
    auth_enabled: bool
    authenticated: bool
    expires_at: datetime | None = None


def get_login_throttle() -> LoginThrottle:
    return login_throttle


def _cookie_kwargs(settings: Settings) -> dict[str, object]:
    # `SameSite=Lax`: o navegador não manda o cookie num POST disparado por outro
    # site (CSRF), mas manda ao seguir um link para o app. `HttpOnly`: script da
    # página não lê o cookie, então um XSS não o leva embora.
    return {
        "path": "/",
        "httponly": True,
        "samesite": "lax",
        "secure": settings.session_cookie_secure,
    }


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(
    payload: LoginRequest,
    response: Response,
    settings: Settings = Depends(get_settings),
    throttle: LoginThrottle = Depends(get_login_throttle),
) -> None:
    if not settings.auth_enabled:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Login desligado: o app só aceita acesso desta máquina. Para ligar, "
            "defina AUTH_PASSWORD_HASH e AUTH_SECRET_KEY.",
        )
    assert settings.auth_password_hash is not None
    assert settings.auth_secret_key is not None

    # Antes de verificar, e não depois: travado, não gasta o scrypt.
    wait = throttle.retry_after()
    if wait is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Tentativas demais. Tente de novo em {wait} s.",
            headers={"Retry-After": str(wait)},
        )

    # Dezenas de ms de CPU: numa thread, para não parar o event loop (e com ele o
    # sync em andamento) durante cada tentativa.
    ok = await asyncio.to_thread(
        verify_password, payload.password, settings.auth_password_hash
    )
    if not ok:
        throttle.record_failure()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Senha incorreta.")

    ttl = settings.session_ttl_hours * 3600
    token = issue_session(
        DEFAULT_TENANT_ID,
        key=signing_key(settings.auth_secret_key, settings.auth_password_hash),
        ttl_seconds=ttl,
        now=time.time(),
    )
    response.set_cookie(SESSION_COOKIE, token, max_age=ttl, **_cookie_kwargs(settings))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, settings: Settings = Depends(get_settings)) -> None:
    """Apaga o cookie deste navegador. Não revoga cópias — ver `app/core/auth.py`."""
    response.delete_cookie(SESSION_COOKIE, **_cookie_kwargs(settings))


@router.get("/session", response_model=SessionRead)
async def session_info(
    request: Request, settings: Settings = Depends(get_settings)
) -> SessionRead:
    """O que a tela de login e a barra de topo precisam saber.

    Também é como o frontend descobre se pode atender por um nome público: com o
    login desligado, o `middleware.ts` recusa qualquer host que não seja local.
    """
    if not settings.auth_enabled:
        return SessionRead(auth_enabled=False, authenticated=False)
    session = current_session(request.scope)
    return SessionRead(
        auth_enabled=True,
        authenticated=session is not None,
        expires_at=(
            datetime.fromtimestamp(session.expires_at, UTC) if session is not None else None
        ),
    )
