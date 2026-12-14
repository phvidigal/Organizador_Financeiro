"""Configuração da aplicação, carregada do ambiente uma única vez no boot."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, PostgresDsn, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.auth import parse_password_hash

# Nomes pelos quais o app é alcançado sem sair da máquina: o navegador do host e a
# rede interna do compose. Fora daqui, só por `PUBLIC_HOSTS`, que exige login.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "backend"})

MIN_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Fora do Docker, lê o .env da raiz do repositório. Dentro do Docker, as
        # variáveis já vêm do compose e o arquivo simplesmente não existe.
        env_file="../.env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Sem isto, o erro de validação repete o valor recebido — e o de
        # `_public_access_needs_login` repetiria o ambiente inteiro, segredos
        # inclusive, no log do container que se recusou a subir.
        hide_input_in_errors=True,
    )

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # --- Banco ---------------------------------------------------------------
    # Conexão da aplicação: role app_user, sujeito ao RLS.
    database_url: PostgresDsn
    # Conexão das migrations: role owner, que ignora RLS e pode criar tabelas.
    alembic_database_url: PostgresDsn | None = None
    # Pooler em modo transação (o Supavisor do Supabase na porta 6543, ou um
    # PgBouncer): cada transação pode cair numa conexão diferente do Postgres, e
    # um prepared statement criado numa não existe na outra. Com isto ligado, o
    # asyncpg não guarda statements entre transações (`app/core/db.py`). O
    # `SET LOCAL app.tenant_id` vale por transação, e por isso continua correto.
    # No modo sessão (porta 5432), deixe desligado.
    database_transaction_pooler: bool = False

    test_database_url: PostgresDsn | None = None
    test_app_database_url: PostgresDsn | None = None

    # --- Pluggy ---------------------------------------------------------------
    pluggy_client_id: str | None = None
    pluggy_client_secret: str | None = None
    pluggy_base_url: str = "https://api.pluggy.ai"
    pluggy_item_id: str | None = None

    # --- Segurança / LGPD ----------------------------------------------------
    app_encryption_key: str | None = None

    # Valores aceitos no header `Host`. É o que barra DNS rebinding: uma página
    # maliciosa que faça o próprio domínio resolver para 127.0.0.1 chega aqui com
    # `Host: dominio-dela`, e é recusada antes de qualquer rota. `backend` é o nome
    # do serviço no compose — o Server Component do Next chama por ele.
    #
    # Só nomes locais, e isso é verificado no boot (ver `_hosts_are_local`). O que
    # vem de fora entra por `public_hosts`.
    allowed_hosts: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: sorted(LOCAL_HOSTS)
    )

    # Nomes pelos quais o app é publicado fora da máquina (ex.:
    # `financas.exemplo.com`). Vazio = só local. Somam-se a `allowed_hosts`, e a
    # origem `https://<nome>` entra sozinha na checagem de escrita. Exige login e
    # cookie `Secure` — ver `_public_access_needs_login`.
    public_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # --- Login (um usuário) ------------------------------------------------------
    # Os dois juntos ligam o login; nenhum dos dois, app só local como antes. Ver
    # `app/core/auth.py`. O hash sai de `python -m app.scripts.hash_password`.
    auth_password_hash: str | None = None
    auth_secret_key: str | None = None
    # `true` atrás de HTTPS: o navegador só devolve o cookie em conexão cifrada.
    # Em http://localhost o cookie `Secure` não seria gravado, daí o padrão.
    session_cookie_secure: bool = False
    session_ttl_hours: int = Field(default=24 * 7, ge=1, le=24 * 90)

    # --- Coleta agendada ---------------------------------------------------------
    # De quanto em quanto tempo o backend relê as conexões na Pluggy sozinho.
    # 0 desliga (o padrão): a coleta fica no botão de `/conexoes`. Ver
    # `app/services/sync_schedule.py`.
    sync_interval_hours: float = Field(default=0, ge=0)

    # `GET /pluggy/diagnostics` despeja a resposta da Pluggy. Desligado por padrão:
    # liga-se para depurar um connector novo e desliga-se em seguida.
    enable_pluggy_diagnostics: bool = False

    # `NoDecode` desliga o parse automático que o pydantic-settings faz em campos
    # de tipo complexo: sem ele, a fonte de ambiente tenta `json.loads` na string
    # e falha antes de o validador abaixo receber o valor.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    @field_validator("cors_origins", "allowed_hosts", "public_hosts", mode="before")
    @classmethod
    def _split_csv(cls, v: object) -> object:
        # No .env a variável é uma string separada por vírgula.
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    @field_validator("allowed_hosts")
    @classmethod
    def _hosts_are_local(cls, v: list[str]) -> list[str]:
        """Recusa subir aceitando host de fora da máquina por esta variável.

        Host de fora entra por `PUBLIC_HOSTS`, que só é aceita com login ligado. Esta
        lista fica só com os nomes locais para que abrir o app não aconteça por um
        caminho que pule aquela checagem.
        """
        foreign = [host for host in v if host not in LOCAL_HOSTS]
        if foreign:
            raise ValueError(
                f"ALLOWED_HOSTS com host fora da máquina ({', '.join(foreign)}): "
                "publicar o app vai em PUBLIC_HOSTS, que exige o login ligado"
            )
        return v

    @field_validator("public_hosts")
    @classmethod
    def _public_hosts_are_plain_names(cls, v: list[str]) -> list[str]:
        """Só o nome: sem esquema, porta, caminho ou curinga.

        Curinga aceitaria qualquer subdomínio — inclusive um que outra pessoa
        controle, se o DNS for de terceiros.
        """
        hosts = [host.lower() for host in v]
        bad = [h for h in hosts if any(c in h for c in "*/:@ ") or not h]
        if bad:
            raise ValueError(
                f"PUBLIC_HOSTS aceita só o nome do host, como `financas.exemplo.com` "
                f"(recusado: {', '.join(bad)})"
            )
        return hosts

    @model_validator(mode="after")
    def _public_access_needs_login(self) -> "Settings":
        """Login coerente, e app publicado só com login e cookie `Secure`.

        É a trava que substituiu "nunca sair da máquina": quem alcança a API lê e
        altera o extrato inteiro, então pôr um nome em `PUBLIC_HOSTS` sem login, ou
        com o cookie de sessão viajando em texto claro, precisa impedir o boot com
        uma mensagem que diga o que falta — e não funcionar em silêncio.
        """
        has_hash = self.auth_password_hash is not None
        has_key = self.auth_secret_key is not None
        if has_hash != has_key:
            raise ValueError(
                "AUTH_PASSWORD_HASH e AUTH_SECRET_KEY vão juntos: os dois ligam o "
                "login, nenhum dos dois o desliga"
            )
        if self.auth_secret_key is not None and (
            len(self.auth_secret_key) < MIN_SECRET_KEY_LENGTH
        ):
            raise ValueError(
                f"AUTH_SECRET_KEY curta demais (mínimo {MIN_SECRET_KEY_LENGTH} "
                "caracteres); gere com "
                '`python -c "import secrets; print(secrets.token_urlsafe(48))"`'
            )
        if self.auth_password_hash is not None:
            parse_password_hash(self.auth_password_hash)

        if self.public_hosts:
            missing = []
            if not self.auth_enabled:
                missing.append("o login (AUTH_PASSWORD_HASH e AUTH_SECRET_KEY)")
            if not self.session_cookie_secure:
                missing.append("HTTPS com SESSION_COOKIE_SECURE=true")
            if missing:
                raise ValueError(
                    f"PUBLIC_HOSTS ({', '.join(self.public_hosts)}) abre o app para a "
                    f"rede e exige {' e '.join(missing)}"
                )
        return self

    @property
    def auth_enabled(self) -> bool:
        return self.auth_password_hash is not None and self.auth_secret_key is not None

    @property
    def trusted_hosts(self) -> list[str]:
        """O que o `TrustedHostMiddleware` aceita: os locais e os publicados."""
        return [*self.allowed_hosts, *self.public_hosts]

    @property
    def trusted_origins(self) -> list[str]:
        """Origens de onde se aceita escrita: as do CORS e `https://` dos publicados."""
        return [*self.cors_origins, *(f"https://{host}" for host in self.public_hosts)]

    @field_validator(
        "pluggy_client_id",
        "pluggy_client_secret",
        "pluggy_item_id",
        "app_encryption_key",
        "auth_password_hash",
        "auth_secret_key",
        mode="before",
    )
    @classmethod
    def _strip_optional_secret(cls, v: object) -> object:
        """Remove espaço em volta de valor colado no `.env`, e trata vazio como ausente.

        `PLUGGY_CLIENT_ID= abc` (com o espaço depois do `=`) é artefato comum de
        copiar do navegador, e o espaço viaja junto até o corpo da requisição. A
        Pluggy responde 401 sem dizer por quê, e o valor *parece* certo em qualquer
        inspeção visual — o erro só aparece contando caracteres.

        Vazio vira `None` para que "não configurado" tenha um significado só: é o
        que faz `get_pluggy_client` responder 503 explicando o que falta, em vez de
        tentar autenticar com string vazia e devolver um 401 confuso.
        """
        if isinstance(v, str):
            return v.strip() or None
        return v

    @field_validator("pluggy_base_url", mode="before")
    @classmethod
    def _strip_url(cls, v: object) -> object:
        """Mesma limpeza, sem converter vazio em `None`: estes campos são `str`."""
        return v.strip() if isinstance(v, str) else v

    @property
    def sync_database_url(self) -> str:
        """DSN síncrona para o Alembic.

        Prefere `ALEMBIC_DATABASE_URL` (role owner). Sem ela, cai na DSN da
        aplicação com o driver trocado — o que funciona quando app e migrations
        usam o mesmo role, mas falha ao criar tabelas se `app_user` estiver
        corretamente sem privilégio de DDL.
        """
        url = str(self.alembic_database_url or self.database_url)
        return url.replace("+asyncpg", "+psycopg")


@lru_cache
def get_settings() -> Settings:
    """Cacheado: a validação acontece no primeiro acesso (boot), não a cada request.

    Faltando variável obrigatória, o processo morre ao subir em vez de devolver
    500 no primeiro request.
    """
    return Settings()  # type: ignore[call-arg]
