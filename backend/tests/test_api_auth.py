"""Login de um usuário, contra o `create_app()` inteiro.

App montado de verdade, e não o middleware isolado: o que importa é a ordem em que
Host, CORS, Origin e sessão envolvem as rotas — um 401 sem os cabeçalhos do CORS,
ou um preflight barrado por falta de cookie, só aparecem assim.

`resolve_tenant_id` **não** é sobrescrito aqui (ao contrário de
`test_api_security.py`): o tenant vir da sessão, e não do header, é o que está
sob teste.
"""

import uuid

import httpx
import pytest
from fastapi import Depends

from app.api.v1.auth import get_login_throttle
from app.core.auth import SESSION_COOKIE, LoginThrottle, hash_password
from app.core.config import Settings
from app.core.tenancy import get_tenant_session, resolve_tenant_id
from app.main import create_app
from tests.conftest import TENANT_A

# Mesmo event loop das fixtures de sessão (ver pyproject.toml).
pytestmark = pytest.mark.asyncio(loop_scope="session")

PASSWORD = "uma frase longa o bastante"
HASH = hash_password(PASSWORD)
SECRET = "k" * 48
PUBLIC = "financas.exemplo.com"


def settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql+asyncpg://u:p@db:5432/finance",
        "auth_password_hash": HASH,
        "auth_secret_key": SECRET,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


@pytest.fixture
def api(app_tenant_session, tenants):
    def build(
        config: Settings | None = None,
        *,
        host: str = "localhost",
        scheme: str = "http",
        throttle: LoginThrottle | None = None,
    ) -> httpx.AsyncClient:
        app = create_app(config if config is not None else settings())

        async def override_session(tenant_id: uuid.UUID = Depends(resolve_tenant_id)):
            async with app_tenant_session(tenant_id) as session:
                yield session

        app.dependency_overrides[get_tenant_session] = override_session
        fresh = throttle or LoginThrottle()
        app.dependency_overrides[get_login_throttle] = lambda: fresh
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=f"{scheme}://{host}"
        )

    return build


async def login(client: httpx.AsyncClient, password: str = PASSWORD) -> httpx.Response:
    return await client.post("/auth/login", json={"password": password})


async def test_protected_route_without_session_is_401(api) -> None:
    async with api() as client:
        response = await client.get("/transactions")

    assert response.status_code == 401
    assert "/login" in response.json()["detail"]


@pytest.mark.parametrize("path", ["/health/live", "/auth/session"])
async def test_public_routes_answer_without_session(api, path: str) -> None:
    async with api() as client:
        response = await client.get(path)

    assert response.status_code == 200


async def test_wrong_password_is_401_and_sets_no_cookie(api) -> None:
    async with api() as client:
        response = await login(client, "senha errada")

    assert response.status_code == 401
    assert "set-cookie" not in response.headers


async def test_login_sets_a_hardened_cookie_and_opens_the_api(api) -> None:
    async with api() as client:
        response = await login(client)
        cookie = response.headers["set-cookie"]

        assert response.status_code == 204
        assert cookie.startswith(f"{SESSION_COOKIE}=")
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Path=/" in cookie
        assert "Max-Age=604800" in cookie  # 7 dias
        assert "Secure" not in cookie  # http://localhost: o navegador o descartaria

        assert (await client.get("/transactions")).status_code == 200
        session = (await client.get("/auth/session")).json()
        assert session["auth_enabled"] is True
        assert session["authenticated"] is True
        assert session["expires_at"] is not None


async def test_secure_cookie_when_configured(api) -> None:
    async with api(settings(session_cookie_secure=True)) as client:
        response = await login(client)

    assert "Secure" in response.headers["set-cookie"]


async def test_tampered_cookie_is_401(api) -> None:
    async with api() as client:
        await login(client)
        token = client.cookies[SESSION_COOKIE]
        client.cookies.set(SESSION_COOKIE, token[:-2] + "xx")

        assert (await client.get("/transactions")).status_code == 401


async def test_cookie_from_another_secret_is_401(api) -> None:
    """Trocar `AUTH_SECRET_KEY` é como se revoga toda sessão emitida."""
    async with api() as client:
        await login(client)
        token = client.cookies[SESSION_COOKIE]

    async with api(settings(auth_secret_key="z" * 48)) as client:
        client.cookies.set(SESSION_COOKIE, token)
        assert (await client.get("/transactions")).status_code == 401


async def test_logout_clears_the_cookie(api) -> None:
    async with api() as client:
        await login(client)
        response = await client.post("/auth/logout")

        assert response.status_code == 204
        assert 'of_session=""' in response.headers["set-cookie"]
        assert "Max-Age=0" in response.headers["set-cookie"]
        assert (await client.get("/transactions")).status_code == 401


async def test_tenant_comes_from_the_session_not_the_header(api, account_a) -> None:
    """Com login, `X-Tenant-Id` é ignorado: um header que o cliente escolhe não
    decide de quem é o extrato. A sessão é do tenant padrão; `account_a` é do A."""
    header = {"X-Tenant-Id": str(TENANT_A)}

    async with api() as client:
        await login(client)
        with_login = await client.get("/accounts", headers=header)

    async with api(settings(auth_password_hash=None, auth_secret_key=None)) as client:
        without_login = await client.get("/accounts", headers=header)

    assert with_login.status_code == 200
    assert str(account_a) not in {a["id"] for a in with_login.json()}
    # Controle: sem login, o header ainda vale (app só local, como antes).
    assert str(account_a) in {a["id"] for a in without_login.json()}


async def test_too_many_failures_lock_the_login(api) -> None:
    throttle = LoginThrottle(max_failures=2, window_seconds=60)
    async with api(throttle=throttle) as client:
        assert (await login(client, "errada 1")).status_code == 401
        assert (await login(client, "errada 2")).status_code == 401
        # Travado, nem a senha certa entra: a trava vem antes do scrypt.
        locked = await login(client)

    assert locked.status_code == 429
    assert 1 <= int(locked.headers["Retry-After"]) <= 60


async def test_login_off_keeps_the_app_open_and_says_so(api) -> None:
    async with api(settings(auth_password_hash=None, auth_secret_key=None)) as client:
        attempt = await login(client)
        session = (await client.get("/auth/session")).json()
        data = await client.get("/transactions")

    assert attempt.status_code == 404
    assert session == {"auth_enabled": False, "authenticated": False, "expires_at": None}
    assert data.status_code == 200


async def test_public_host_is_accepted_with_login(api) -> None:
    config = settings(public_hosts=PUBLIC, session_cookie_secure=True)
    async with api(config, host=PUBLIC, scheme="https") as client:
        response = await client.post(
            "/auth/login", json={"password": PASSWORD}, headers={"Origin": f"https://{PUBLIC}"}
        )
        assert response.status_code == 204
        assert (await client.get("/transactions")).status_code == 200


async def test_unknown_host_is_still_refused(api) -> None:
    config = settings(public_hosts=PUBLIC, session_cookie_secure=True)
    async with api(config, host="evil.example") as client:
        response = await client.get("/auth/session")

    assert response.status_code == 400


async def test_preflight_and_401_both_carry_cors(api) -> None:
    """O preflight chega sem cookie e não pode esbarrar na sessão; e o 401 precisa
    dos cabeçalhos do CORS, senão a tela vê um erro de rede em vez de "entre de novo"."""
    origin = "http://localhost:3000"
    async with api() as client:
        preflight = await client.options(
            "/transactions",
            headers={"Origin": origin, "Access-Control-Request-Method": "PATCH"},
        )
        denied = await client.get("/transactions", headers={"Origin": origin})

    assert preflight.status_code == 200
    assert denied.status_code == 401
    assert denied.headers["access-control-allow-origin"] == origin
