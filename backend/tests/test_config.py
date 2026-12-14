"""Higienização das variáveis de ambiente.

Módulo síncrono, sem banco: `Settings` é validação pura do que veio do ambiente.

As variáveis entram por `monkeypatch.setenv`, e não por kwargs do construtor, para
exercitar o caminho real — o pydantic-settings só faz o parse da fonte de ambiente
por lá; kwargs em maiúsculo cairiam no `extra="ignore"` e o teste passaria verde
sem testar nada.
"""

import pytest
from pydantic import ValidationError

from app.core.auth import hash_password
from app.core.config import Settings

# Único campo obrigatório; sem ele a validação falha antes de chegar ao que importa.
DATABASE_URL = "postgresql+asyncpg://u:p@db:5432/finance"

PLUGGY_VARS = (
    "PLUGGY_CLIENT_ID",
    "PLUGGY_CLIENT_SECRET",
    "PLUGGY_ITEM_ID",
    "PLUGGY_BASE_URL",
    "CORS_ORIGINS",
    "ALLOWED_HOSTS",
    "ENABLE_PLUGGY_DIAGNOSTICS",
    "PUBLIC_HOSTS",
    "AUTH_PASSWORD_HASH",
    "AUTH_SECRET_KEY",
    "SESSION_COOKIE_SECURE",
    "SYNC_INTERVAL_HOURS",
    "DATABASE_TRANSACTION_POOLER",
)

# Um hash só para o módulo: cada um custa dezenas de ms de scrypt.
LOGIN = {
    "AUTH_PASSWORD_HASH": hash_password("uma frase longa o bastante"),
    "AUTH_SECRET_KEY": "k" * 48,
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch):
    """Ambiente limpo. `_env_file=None` impede que o `.env` real vaze para o teste."""
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    for name in PLUGGY_VARS:
        monkeypatch.delenv(name, raising=False)

    def build(**values: str) -> Settings:
        for name, value in values.items():
            monkeypatch.setenv(name, value)
        return Settings(_env_file=None)  # type: ignore[call-arg]

    return build


def test_pasted_credentials_are_stripped(env) -> None:
    """`PLUGGY_CLIENT_ID= abc` é artefato de copiar do navegador. O espaço viajaria
    até o corpo da requisição, a Pluggy responderia 401, e o valor pareceria certo
    em qualquer inspeção visual — o erro só aparece contando caracteres."""
    settings = env(
        PLUGGY_CLIENT_ID=" 0a1b2c3d-4e5f-6789-abcd-ef0123456789",
        PLUGGY_CLIENT_SECRET="segredo-com-espaco-no-fim  ",
        PLUGGY_ITEM_ID="\t46a4a03c-0000-0000-0000-000000000000\n",
    )

    assert settings.pluggy_client_id == "0a1b2c3d-4e5f-6789-abcd-ef0123456789"
    assert settings.pluggy_client_secret == "segredo-com-espaco-no-fim"
    assert settings.pluggy_item_id == "46a4a03c-0000-0000-0000-000000000000"


def test_blank_optional_setting_means_absent(env) -> None:
    """Um significado só para "não configurado".

    É o que faz `get_pluggy_client` responder 503 dizendo o que falta, em vez de
    tentar autenticar com string vazia e devolver um 401 confuso.
    """
    settings = env(PLUGGY_CLIENT_ID="   ", PLUGGY_CLIENT_SECRET="")

    assert settings.pluggy_client_id is None
    assert settings.pluggy_client_secret is None


def test_urls_are_stripped_without_becoming_none(env) -> None:
    """Este campo é `str` com default; virar `None` quebraria a validação."""
    settings = env(PLUGGY_BASE_URL=" https://api.pluggy.ai ")

    assert settings.pluggy_base_url == "https://api.pluggy.ai"


def test_defaults_survive_when_nothing_is_set(env) -> None:
    settings = env()

    assert settings.pluggy_base_url == "https://api.pluggy.ai"
    assert settings.pluggy_client_id is None
    assert settings.environment == "development"
    # O diagnóstico despeja a resposta da Pluggy: só liga quem pedir.
    assert settings.enable_pluggy_diagnostics is False


@pytest.mark.parametrize("raw", ["http://a:3000,http://b:3001", " http://a:3000 , http://b:3001 "])
def test_cors_origins_split_ignores_surrounding_space(env, raw: str) -> None:
    assert env(CORS_ORIGINS=raw).cors_origins == ["http://a:3000", "http://b:3001"]


def test_allowed_hosts_default_is_local_only(env) -> None:
    assert set(env().allowed_hosts) == {"localhost", "127.0.0.1", "::1", "backend"}


def test_allowed_hosts_accepts_a_local_subset(env) -> None:
    assert env(ALLOWED_HOSTS=" localhost , backend ").allowed_hosts == ["localhost", "backend"]


@pytest.mark.parametrize("raw", ["localhost,192.168.0.10", "meu-pc.local", "*"])
def test_foreign_allowed_host_refuses_to_boot(env, raw: str) -> None:
    """Abrir o app para a rede tem de passar por `PUBLIC_HOSTS`, que exige login —
    e não por esta variável, que pularia a checagem. Mesmo com login ligado."""
    with pytest.raises(ValidationError, match="PUBLIC_HOSTS"):
        env(ALLOWED_HOSTS=raw, **LOGIN)


def test_login_is_off_by_default(env) -> None:
    settings = env()

    assert settings.auth_enabled is False
    assert settings.public_hosts == []
    assert settings.sync_interval_hours == 0


@pytest.mark.parametrize("only", ["AUTH_PASSWORD_HASH", "AUTH_SECRET_KEY"])
def test_half_configured_login_refuses_to_boot(env, only: str) -> None:
    """Metade do login não pode virar "login desligado" sem ninguém perceber."""
    with pytest.raises(ValidationError, match="vão juntos"):
        env(**{only: LOGIN[only]})


def test_short_secret_key_refuses_to_boot(env) -> None:
    with pytest.raises(ValidationError, match="curta demais"):
        env(AUTH_PASSWORD_HASH=LOGIN["AUTH_PASSWORD_HASH"], AUTH_SECRET_KEY="curta")


def test_plain_text_password_in_hash_variable_refuses_to_boot(env) -> None:
    """Pôr a senha em si no lugar do hash é o erro mais provável na configuração."""
    with pytest.raises(ValidationError, match="malformado"):
        env(AUTH_PASSWORD_HASH="minha senha", AUTH_SECRET_KEY=LOGIN["AUTH_SECRET_KEY"])


def test_public_host_without_login_refuses_to_boot(env) -> None:
    with pytest.raises(ValidationError, match="exige o login"):
        env(PUBLIC_HOSTS="financas.exemplo.com", SESSION_COOKIE_SECURE="true")


def test_public_host_without_secure_cookie_refuses_to_boot(env) -> None:
    """O cookie de sessão em texto claro vale tanto quanto a senha."""
    with pytest.raises(ValidationError, match="HTTPS"):
        env(PUBLIC_HOSTS="financas.exemplo.com", **LOGIN)


def test_public_host_with_login_and_https_boots(env) -> None:
    settings = env(
        PUBLIC_HOSTS=" Financas.Exemplo.com ", SESSION_COOKIE_SECURE="true", **LOGIN
    )

    assert settings.auth_enabled is True
    assert settings.public_hosts == ["financas.exemplo.com"]
    assert "financas.exemplo.com" in settings.trusted_hosts
    assert "backend" in settings.trusted_hosts  # o Server Component continua chegando
    assert "https://financas.exemplo.com" in settings.trusted_origins
    assert "http://financas.exemplo.com" not in settings.trusted_origins


@pytest.mark.parametrize(
    "raw", ["https://financas.exemplo.com", "financas.exemplo.com:443", "*.exemplo.com", "*"]
)
def test_public_host_must_be_a_plain_name(env, raw: str) -> None:
    with pytest.raises(ValidationError, match="só o nome do host"):
        env(PUBLIC_HOSTS=raw, SESSION_COOKIE_SECURE="true", **LOGIN)


def test_boot_error_does_not_echo_the_environment(env) -> None:
    """O erro de `_public_access_needs_login` é do modelo inteiro: sem
    `hide_input_in_errors`, o pydantic repetiria o ambiente — segredos inclusive —
    no log do container que se recusou a subir."""
    with pytest.raises(ValidationError) as exc:
        env(PUBLIC_HOSTS="financas.exemplo.com", **LOGIN)

    message = str(exc.value)
    assert "HTTPS" in message
    assert LOGIN["AUTH_SECRET_KEY"][:8] not in message
    assert "input_value" not in message


def test_transaction_pooler_disables_statement_caches() -> None:
    """Pooler em modo transação: nenhum cache, e nome único por statement."""
    from app.core.db import connect_args

    assert connect_args(False) == {}

    args = connect_args(True)
    assert args["statement_cache_size"] == 0
    assert args["prepared_statement_cache_size"] == 0
    name = args["prepared_statement_name_func"]
    assert name() != name()


def test_transaction_pooler_is_off_unless_asked(env) -> None:
    assert env().database_transaction_pooler is False
    assert env(DATABASE_TRANSACTION_POOLER="true").database_transaction_pooler is True
