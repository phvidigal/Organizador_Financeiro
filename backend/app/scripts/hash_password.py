"""Gera o `AUTH_PASSWORD_HASH` para o `.env`.

    docker compose exec backend python -m app.scripts.hash_password

Pede a senha duas vezes, sem eco, e imprime só o hash. A senha não passa pela
linha de comando (ficaria no histórico do shell) nem é gravada em lugar nenhum.
Sem terminal (`echo ... | python -m ...`), lê uma linha da entrada padrão.
"""

import getpass
import sys

from app.core.auth import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH, hash_password


def main() -> int:
    if sys.stdin.isatty():
        password = getpass.getpass("Senha: ")
        if getpass.getpass("De novo: ") != password:
            print("As duas não conferem.", file=sys.stderr)
            return 1
    else:
        password = sys.stdin.readline().rstrip("\r\n")

    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        print(
            f"A senha precisa ter de {MIN_PASSWORD_LENGTH} a {MAX_PASSWORD_LENGTH} "
            "caracteres. O login fica exposto à internet: prefira uma frase longa.",
            file=sys.stderr,
        )
        return 1

    print(hash_password(password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
