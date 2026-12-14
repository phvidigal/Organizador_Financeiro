"""Senha, sessão e trava de tentativas — `app/core/auth.py`, sem banco nem app.

Módulo síncrono (ver CLAUDE.md: teste síncrono não pode morar num módulo com o
marcador do asyncio).
"""

import uuid

import pytest

from app.core.auth import (
    LoginThrottle,
    hash_password,
    issue_session,
    parse_password_hash,
    read_session,
    signing_key,
    verify_password,
)

PASSWORD = "uma frase longa o bastante"
# Um hash só para o módulo: cada um custa dezenas de ms de scrypt.
HASH = hash_password(PASSWORD)
SECRET = "s" * 48
TENANT = uuid.UUID("00000000-0000-0000-0000-000000000001")
NOW = 1_800_000_000.0


def test_password_round_trip() -> None:
    assert verify_password(PASSWORD, HASH)
    assert not verify_password(PASSWORD + " ", HASH)
    assert not verify_password("", HASH)


def test_same_password_gets_a_different_salt() -> None:
    assert hash_password(PASSWORD) != HASH


def test_hash_has_no_dollar_sign() -> None:
    """O `.env` passa pela interpolação do Compose: `$32768` viraria variável."""
    assert "$" not in HASH
    assert HASH.startswith("scrypt:32768:8:1:")


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "senha-em-texto-claro",
        "scrypt$32768$8$1$c2FsdA$aGFzaA",  # o formato de costume, com `$`
        "scrypt:1024:8:1:c2FsdHNhbHQ:aGFzaA",  # n baixo demais
        "scrypt:30000:8:1:c2FsdHNhbHQ:aGFzaA",  # n que não é potência de 2
        "scrypt:32768:8:1:c2FsdHNhbHQ:",  # sem hash
        "argon2:32768:8:1:c2FsdHNhbHQ:aGFzaA",
    ],
)
def test_malformed_hash_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="hash_password"):
        parse_password_hash(bad)


def key(password_hash: str = HASH, secret: str = SECRET) -> bytes:
    return signing_key(secret, password_hash)


def test_session_round_trip() -> None:
    token = issue_session(TENANT, key=key(), ttl_seconds=3600, now=NOW)
    session = read_session(token, key=key(), now=NOW + 10)

    assert session is not None
    assert session.tenant_id == TENANT
    assert session.expires_at == int(NOW) + 3600


def test_expired_session_is_refused() -> None:
    token = issue_session(TENANT, key=key(), ttl_seconds=3600, now=NOW)
    assert read_session(token, key=key(), now=NOW + 3600) is None


def test_tampered_session_is_refused() -> None:
    """Trocar o tenant ou estender a validade invalida a assinatura."""
    token = issue_session(TENANT, key=key(), ttl_seconds=3600, now=NOW)
    _, tenant, expires, sig = token.split(".")
    other = uuid.uuid4()

    assert read_session(f"v1.{other}.{expires}.{sig}", key=key(), now=NOW) is None
    assert read_session(f"v1.{tenant}.{int(expires) + 999}.{sig}", key=key(), now=NOW) is None
    assert read_session(token + "x", key=key(), now=NOW) is None
    assert read_session("lixo", key=key(), now=NOW) is None


def test_changing_password_or_secret_drops_every_session() -> None:
    """É o único jeito de revogar um cookie copiado — ver o cabeçalho de auth.py."""
    token = issue_session(TENANT, key=key(), ttl_seconds=3600, now=NOW)

    other_password = key(password_hash=hash_password("outra frase longa"))
    assert read_session(token, key=other_password, now=NOW) is None
    assert read_session(token, key=key(secret="t" * 48), now=NOW) is None


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_throttle_blocks_after_max_failures_and_slides() -> None:
    clock = FakeClock()
    throttle = LoginThrottle(max_failures=3, window_seconds=60, clock=clock)

    for _ in range(3):
        assert throttle.retry_after() is None
        throttle.record_failure()
        clock.now += 10

    # Falhas em t=0, 10 e 20; agora t=30. A primeira sai da janela em t=60.
    assert throttle.retry_after() == 30

    clock.now = 60
    assert throttle.retry_after() is None  # a de t=0 saiu: sobram duas


def test_throttle_never_says_zero_seconds() -> None:
    """`Retry-After: 0` convidaria o cliente a tentar de novo na hora."""
    clock = FakeClock()
    throttle = LoginThrottle(max_failures=1, window_seconds=1, clock=clock)
    throttle.record_failure()
    clock.now = 0.9999

    assert throttle.retry_after() == 1
