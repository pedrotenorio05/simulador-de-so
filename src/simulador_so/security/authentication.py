"""Hash de senha e autenticação.

- As senhas passam por **PBKDF2-HMAC-SHA256** (``hashlib.pbkdf2_hmac``) com um
  **salt aleatório de 16 bytes** por senha e número de iterações
  configurável. SHA-256 puro, mesmo com salt, seria rápido demais para
  proteger senhas contra ataque de dicionário.
- A senha em texto nunca é guardada, impressa, registrada em log nem
  publicada em evento: só o salt e o resultado da derivação.
- A comparação usa ``hmac.compare_digest`` (tempo constante).
- O salt vem de :mod:`secrets`, de propósito **fora** da semente do
  simulador: um salt previsível enfraqueceria o hash. Isso não afeta a
  reprodutibilidade, pois o salt não influencia nenhuma saída.
- A falha de login é **genérica**: usuário inexistente, senha errada e conta
  bloqueada produzem a mesma mensagem. Para um usuário inexistente, uma
  derivação é feita mesmo assim, para que o custo seja o mesmo.
- Depois de ``max_failed_logins`` falhas seguidas, a conta é bloqueada até um
  administrador desbloqueá-la.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Protocol

from simulador_so.domain.errors import AuthenticationFailed, InvalidArgument

ALGORITHM = "pbkdf2_sha256"
SALT_BYTES = 16
GENERIC_FAILURE = (
    "falha de autenticação: usuário ou senha inválidos, ou conta bloqueada"
)


@dataclass(frozen=True, slots=True)
class PasswordHash:
    algorithm: str
    iterations: int
    salt: bytes
    digest: bytes

    def __repr__(self) -> str:  # não expõe salt nem digest em logs
        return f"PasswordHash({self.algorithm}, {self.iterations} iterações)"


class PasswordHasher:
    def __init__(self, iterations: int, min_length: int) -> None:
        self._iterations = iterations
        self._min_length = min_length

    @property
    def iterations(self) -> int:
        return self._iterations

    def validate(self, password: str) -> None:
        if not isinstance(password, str) or len(password) < self._min_length:
            raise InvalidArgument(
                f"a senha precisa ter ao menos {self._min_length} caracteres"
            )

    def hash(self, password: str) -> PasswordHash:
        self.validate(password)
        salt = secrets.token_bytes(SALT_BYTES)
        return PasswordHash(
            ALGORITHM,
            self._iterations,
            salt,
            self._derive(password, salt, self._iterations),
        )

    def verify(self, password: str, stored: PasswordHash) -> bool:
        candidate = self._derive(password, stored.salt, stored.iterations)
        return hmac.compare_digest(candidate, stored.digest)

    def burn(self, password: str) -> None:
        """Faz uma derivação descartável (usuário inexistente: mesmo custo)."""
        self._derive(password, bytes(SALT_BYTES), self._iterations)

    @staticmethod
    def _derive(password: str, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


class _Account(Protocol):
    password: PasswordHash | None
    failed_logins: int
    locked: bool


@dataclass(frozen=True, slots=True)
class LoginOutcome:
    """Resultado interno de uma tentativa (para auditoria, nunca para o usuário)."""

    success: bool
    reason: str
    locked_now: bool = False


class Authenticator:
    def __init__(self, hasher: PasswordHasher, max_failed_logins: int) -> None:
        self._hasher = hasher
        self._max_failed = max_failed_logins

    def check(self, account: _Account | None, password: str) -> LoginOutcome:
        """Verifica a senha e atualiza o contador de falhas da conta.

        Devolve o motivo real (para a auditoria). Quem chama deve mostrar ao
        usuário apenas :data:`GENERIC_FAILURE` quando ``success`` é falso.
        """
        if account is None:
            self._hasher.burn(password)
            return LoginOutcome(False, "usuário inexistente")
        if account.locked:
            self._hasher.burn(password)
            return LoginOutcome(False, "conta bloqueada")
        if account.password is None:
            self._hasher.burn(password)
            return LoginOutcome(False, "conta sem senha definida")
        if self._hasher.verify(password, account.password):
            account.failed_logins = 0
            return LoginOutcome(True, "senha correta")
        account.failed_logins += 1
        if account.failed_logins >= self._max_failed:
            account.locked = True
            return LoginOutcome(False, "senha incorreta; conta bloqueada", True)
        return LoginOutcome(False, "senha incorreta")


def fail() -> AuthenticationFailed:
    return AuthenticationFailed(GENERIC_FAILURE)
