"""Login de um usuário só: senha com scrypt, sessão em cookie assinado.

Existe para o app poder sair da máquina do titular (ver `Settings.public_hosts`).
Desligado por padrão: sem `AUTH_PASSWORD_HASH` e `AUTH_SECRET_KEY`, nada aqui
roda e o app se comporta como antes — só local, sem login.

Escolhas, e por quê:

* **scrypt da biblioteca padrão** (`hashlib.scrypt`), e não bcrypt ou argon2:
  nenhuma dependência nova, e o custo é ajustável. Os parâmetros viajam dentro do
  hash, então endurecê-los depois não invalida o que já foi gerado.
* **Sessão sem estado no servidor.** O cookie carrega o tenant e a validade,
  assinados com HMAC. Não há tabela de sessões para limpar nem para vazar.
  A contrapartida é que sair (`/auth/logout`) apaga o cookie *deste* navegador,
  mas não revoga um cookie copiado. Para revogar todos: trocar a senha ou o
  `AUTH_SECRET_KEY` — a chave de assinatura deriva dos dois.
* **Middleware, não dependency.** Uma rota nova nasce protegida; esquecer a
  dependency numa delas não abriria nada. A lista do que é público é explícita e
  curta (`PUBLIC_PATHS`).

Este módulo não importa `config`: `Settings` usa `parse_password_hash` para
recusar subir com hash malformado, e a dependência ao contrário seria circular.
"""

import base64
import hashlib
import hmac
import math
import secrets
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from starlette.requests import cookie_parser
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

SESSION_COOKIE = "of_session"

# Rotas que respondem sem sessão. Caminho exato: `/health/x` não herda nada.
PUBLIC_PATHS = frozenset(
    {"/health", "/health/live", "/auth/login", "/auth/logout", "/auth/session"}
)

# --- Senha ---------------------------------------------------------------------

# n=2^15, r=8: ~32 MiB e algumas dezenas de ms por tentativa. Caro o bastante para
# um vazamento do `.env` não virar a senha em minutos, barato para um login.
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SALT_BYTES = 16
# O padrão do `hashlib` (32 MiB) é exatamente o que n=2^15, r=8 consome, e o
# OpenSSL recusa por um fio. Folga para os parâmetros de um hash futuro também.
_SCRYPT_MAXMEM = 256 * 1024 * 1024

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class PasswordHash:
    n: int
    r: int
    p: int
    salt: bytes
    digest: bytes


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    """`scrypt:<n>:<r>:<p>:<sal>:<hash>`, em base64 url-safe sem `=`.

    Separador `:` e não `$` (o de costume): o `.env` passa pela interpolação do
    Docker Compose, que leria `$32768` como variável e corromperia o valor em
    silêncio.
    """
    salt = salt if salt is not None else secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.scrypt(
        password.encode(),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
        maxmem=_SCRYPT_MAXMEM,
    )
    return f"scrypt:{SCRYPT_N}:{SCRYPT_R}:{SCRYPT_P}:{_b64(salt)}:{_b64(digest)}"


def parse_password_hash(encoded: str) -> PasswordHash:
    """Valida o formato. `ValueError` com mensagem que diz como gerar um válido."""
    parts = encoded.split(":")
    try:
        if len(parts) != 6 or parts[0] != "scrypt":
            raise ValueError
        n, r, p = (int(x) for x in parts[1:4])
        salt, digest = _unb64(parts[4]), _unb64(parts[5])
        if n < 2**14 or n & (n - 1) or r < 1 or p < 1 or len(salt) < 8 or not digest:
            raise ValueError
    except ValueError:
        raise ValueError(
            "AUTH_PASSWORD_HASH malformado; gere com "
            "`docker compose exec backend python -m app.scripts.hash_password`"
        ) from None
    return PasswordHash(n=n, r=r, p=p, salt=salt, digest=digest)


def verify_password(password: str, encoded: str) -> bool:
    """Tempo constante na comparação. Chame fora do event loop: são dezenas de ms."""
    stored = parse_password_hash(encoded)
    candidate = hashlib.scrypt(
        password.encode(),
        salt=stored.salt,
        n=stored.n,
        r=stored.r,
        p=stored.p,
        dklen=len(stored.digest),
        maxmem=_SCRYPT_MAXMEM,
    )
    return hmac.compare_digest(candidate, stored.digest)


# --- Sessão --------------------------------------------------------------------


@dataclass(frozen=True)
class Session:
    tenant_id: uuid.UUID
    expires_at: int  # epoch, segundos


def signing_key(secret_key: str, password_hash: str) -> bytes:
    """Chave das sessões. Deriva da senha também: trocá-la derruba todo cookie."""
    return hmac.new(
        secret_key.encode(), b"session:" + password_hash.encode(), hashlib.sha256
    ).digest()


def _sign(key: bytes, payload: str) -> str:
    return _b64(hmac.new(key, payload.encode(), hashlib.sha256).digest())


def issue_session(tenant_id: uuid.UUID, *, key: bytes, ttl_seconds: int, now: float) -> str:
    payload = f"v1.{tenant_id}.{int(now) + ttl_seconds}"
    return f"{payload}.{_sign(key, payload)}"


def read_session(token: str, *, key: bytes, now: float) -> Session | None:
    """`None` para qualquer coisa que não seja uma sessão válida e dentro do prazo."""
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "v1":
        return None
    payload = ".".join(parts[:3])
    if not hmac.compare_digest(_sign(key, payload), parts[3]):
        return None
    try:
        tenant_id = uuid.UUID(parts[1])
        expires_at = int(parts[2])
    except ValueError:
        return None
    if expires_at <= now:
        return None
    return Session(tenant_id=tenant_id, expires_at=expires_at)


def current_session(scope: Scope) -> Session | None:
    """A sessão que o `AuthMiddleware` validou para este request, se houver."""
    return scope.get("state", {}).get("session")


# --- Tentativas ----------------------------------------------------------------


class LoginThrottle:
    """Janela deslizante de falhas, **global** e por processo.

    Global e não por IP: atrás do proxy reverso todo request chega do mesmo
    endereço, e confiar em `X-Forwarded-For` deixaria o atacante escolher o
    próprio IP. O efeito colateral é que alguém tentando senhas trava também o
    titular — mas só no login: quem já tem sessão continua usando o app.

    Com 10 falhas a cada 15 minutos, são ~1.000 tentativas por dia. Com uma senha
    de 12+ caracteres que não seja de dicionário, isso não chega perto.
    """

    def __init__(
        self,
        *,
        max_failures: int = 10,
        window_seconds: float = 15 * 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self.clock = clock
        self._failures: deque[float] = deque()

    def _prune(self, now: float) -> None:
        while self._failures and self._failures[0] <= now - self.window:
            self._failures.popleft()

    def retry_after(self) -> int | None:
        """Segundos até a próxima tentativa ser aceita, ou `None` se já pode."""
        now = self.clock()
        self._prune(now)
        if len(self._failures) < self.max_failures:
            return None
        return max(1, math.ceil(self._failures[0] + self.window - now))

    def record_failure(self) -> None:
        self._failures.append(self.clock())

    def reset(self) -> None:
        self._failures.clear()


login_throttle = LoginThrottle()


# --- Middleware ----------------------------------------------------------------


class AuthMiddleware:
    """Exige sessão válida em tudo fora de `PUBLIC_PATHS`.

    Com `key=None` (login desligado), não faz nada. Ligado, valida o cookie em
    **todo** request — inclusive nos públicos, para `/auth/session` saber
    responder — e guarda o resultado em `scope["state"]["session"]`, de onde
    `resolve_tenant_id` lê o tenant.

    `OPTIONS` passa: é o preflight do CORS, que o navegador manda sem cookie.
    """

    def __init__(self, app: ASGIApp, *, key: bytes | None) -> None:
        self.app = app
        self.key = key

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.key is None:
            await self.app(scope, receive, send)
            return

        session = None
        for name, value in scope["headers"]:
            if name == b"cookie":
                token = cookie_parser(value.decode("latin-1")).get(SESSION_COOKIE)
                if token:
                    session = read_session(token, key=self.key, now=time.time())
                break
        scope.setdefault("state", {})["session"] = session

        if (
            session is None
            and scope["method"] != "OPTIONS"
            and scope["path"] not in PUBLIC_PATHS
        ):
            response = JSONResponse(
                {"detail": "Sessão ausente ou expirada: entre de novo em /login."},
                status_code=401,
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
