"""Credenciais e permissões no estilo POSIX (rwx para dono, grupo e outros).

A decisão de acesso segue, nesta ordem:

1. se quem pede é o **dono** do objeto, valem os bits do dono;
2. senão, se pertence ao **grupo** do objeto, valem os bits do grupo;
3. senão, valem os bits de **outros**.

Só uma classe é consultada: um dono sem permissão de escrita não ganha
escrita por também ser do grupo. **Administradores** (root e membros do
grupo ``admin``) e o **modo núcleo** do simulador têm acesso total.

Semântica em diretórios:

- ``r`` (leitura): listar os nomes das entradas (``tree``);
- ``x`` (execução): atravessar o diretório, isto é, resolver caminhos que
  passam por ele e entrar nele com ``cd``;
- ``w`` (escrita): criar e remover entradas — junto com ``x``.

Em arquivos, ``r`` permite ler o conteúdo e ``w`` permite gravá-lo; ``x`` não
tem efeito no simulador (não há programas executáveis).
"""

from dataclasses import dataclass
from enum import Enum, IntFlag

from simulador_so.domain.errors import InvalidArgument

DEFAULT_FILE_MODE = 0o644
DEFAULT_DIRECTORY_MODE = 0o755


class Permission(IntFlag):
    READ = 4
    WRITE = 2
    EXECUTE = 1

    @property
    def label(self) -> str:
        names = {
            Permission.READ: "leitura",
            Permission.WRITE: "escrita",
            Permission.EXECUTE: "execução (travessia)",
        }
        return " e ".join(names[p] for p in Permission if p in self)


class AccessClass(Enum):
    OWNER = "dono"
    GROUP = "grupo"
    OTHERS = "outros"
    ADMIN = "administrador"
    KERNEL = "modo núcleo"


@dataclass(frozen=True, slots=True)
class Credentials:
    """Identidade efetiva de quem faz uma operação."""

    uid: int
    gid: int
    groups: frozenset[int]
    name: str
    is_admin: bool = False
    kernel: bool = False


KERNEL = Credentials(
    uid=0, gid=0, groups=frozenset({0}), name="núcleo", is_admin=True, kernel=True
)


@dataclass(frozen=True, slots=True)
class AccessDecision:
    allowed: bool
    access_class: AccessClass


def decide(
    credentials: Credentials, owner: int, group: int, mode: int, wanted: Permission
) -> AccessDecision:
    """Aplica a regra dono → grupo → outros (ou o acesso total de admin/núcleo)."""
    if credentials.kernel:
        return AccessDecision(True, AccessClass.KERNEL)
    if credentials.is_admin:
        return AccessDecision(True, AccessClass.ADMIN)
    if credentials.uid == owner:
        bits, access_class = (mode >> 6) & 0o7, AccessClass.OWNER
    elif group in credentials.groups:
        bits, access_class = (mode >> 3) & 0o7, AccessClass.GROUP
    else:
        bits, access_class = mode & 0o7, AccessClass.OTHERS
    return AccessDecision((bits & int(wanted)) == int(wanted), access_class)


def format_mode(mode: int, *, directory: bool = False) -> str:
    """``0o750`` → ``rwxr-x---`` (com ``d`` na frente para diretórios)."""
    letters = "".join(
        symbol if mode & bit else "-"
        for bit, symbol in zip(
            (0o400, 0o200, 0o100, 0o40, 0o20, 0o10, 0o4, 0o2, 0o1),
            "rwxrwxrwx",
            strict=True,
        )
    )
    return ("d" if directory else "-") + letters


def parse_mode(text: str) -> int:
    """Modo em octal, como no ``chmod``: ``"750"`` ou ``"0750"``."""
    cleaned = text.strip()
    if not cleaned or len(cleaned) > 4 or any(c not in "01234567" for c in cleaned):
        raise InvalidArgument(
            f"modo inválido: {text!r} (use octal, como 755, 750 ou 600)"
        )
    mode = int(cleaned, 8)
    if mode > 0o777:
        raise InvalidArgument(
            "bits especiais (setuid, setgid, sticky) não são suportados"
        )
    return mode
