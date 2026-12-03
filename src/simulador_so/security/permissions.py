"""Credenciais e permissões no estilo POSIX (rwx para dono, grupo e outros).

A decisão de acesso segue, nesta ordem:

1. se quem pede é o **dono** do objeto, valem os bits do dono;
2. senão, se pertence ao **grupo** do objeto, valem os bits do grupo;
3. senão, valem os bits de **outros**.

Só uma classe é consultada: um dono sem permissão de escrita não ganha
escrita por também ser do grupo. **Administradores** (root e membros do
grupo ``admin``) e o **modo núcleo** do simulador têm acesso total.

ACL (POSIX.1e, como ``setfacl``/``getfacl`` no Linux): além dos bits, um nó
pode ter entradas para **usuários nomeados** e **grupos nomeados**, limitadas
por uma **máscara**. Com ACL, a ordem passa a ser:

1. dono → bits do dono (a máscara não se aplica);
2. usuário nomeado na ACL → a entrada dele, filtrada pela máscara;
3. grupo dono ou grupos nomeados de que quem pede faz parte → basta **um**
   deles conceder (cada um filtrado pela máscara); se algum casou e nenhum
   concede, nega sem olhar "outros";
4. outros → bits de outros.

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
    NAMED_USER = "usuário nomeado (ACL)"
    NAMED_GROUP = "grupo nomeado (ACL)"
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
class Acl:
    """Entradas extras de uma ACL: (id, bits rwx) de usuários e grupos.

    ``mask`` limita tudo o que é da classe de grupo (grupo dono, usuários e
    grupos nomeados). Uma ACL sem entradas equivale a não ter ACL.
    """

    users: tuple[tuple[int, int], ...] = ()
    groups: tuple[tuple[int, int], ...] = ()
    mask: int = 0

    @property
    def empty(self) -> bool:
        return not self.users and not self.groups

    def user(self, uid: int) -> int | None:
        return next((bits for who, bits in self.users if who == uid), None)

    def with_entry(
        self, kind: str, principal: int, bits: int, group_bits: int
    ) -> "Acl":
        """Nova ACL com a entrada definida e a máscara recalculada."""
        users, groups = dict(self.users), dict(self.groups)
        (users if kind == "user" else groups)[principal] = _bits(bits)
        return Acl._build(users, groups, group_bits)

    def without_entry(self, kind: str, principal: int, group_bits: int) -> "Acl":
        users, groups = dict(self.users), dict(self.groups)
        table = users if kind == "user" else groups
        if principal not in table:
            raise InvalidArgument("a ACL não tem essa entrada")
        del table[principal]
        return Acl._build(users, groups, group_bits)

    def with_mask(self, mask: int) -> "Acl":
        if self.empty:
            raise InvalidArgument("a máscara só existe com entradas na ACL")
        return Acl(self.users, self.groups, _bits(mask))

    @staticmethod
    def _build(users: dict[int, int], groups: dict[int, int], group_bits: int) -> "Acl":
        # Como o setfacl: a máscara passa a ser a união da classe de grupo.
        mask = group_bits
        for bits in (*users.values(), *groups.values()):
            mask |= bits
        if not users and not groups:
            return Acl()
        return Acl(tuple(sorted(users.items())), tuple(sorted(groups.items())), mask)


def _bits(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 7:
        raise InvalidArgument(f"permissões inválidas: {value!r}")
    return value


NO_ACL = Acl()


@dataclass(frozen=True, slots=True)
class AccessDecision:
    allowed: bool
    access_class: AccessClass


def decide(
    credentials: Credentials,
    owner: int,
    group: int,
    mode: int,
    wanted: Permission,
    acl: Acl = NO_ACL,
) -> AccessDecision:
    """Aplica a regra dono → (ACL) → grupo → outros, ou o acesso total de
    administrador e modo núcleo."""
    if credentials.kernel:
        return AccessDecision(True, AccessClass.KERNEL)
    if credentials.is_admin:
        return AccessDecision(True, AccessClass.ADMIN)
    want = int(wanted)
    if credentials.uid == owner:
        bits, access_class = (mode >> 6) & 0o7, AccessClass.OWNER
    elif not acl.empty:
        return _decide_with_acl(credentials, group, mode, want, acl)
    elif group in credentials.groups:
        bits, access_class = (mode >> 3) & 0o7, AccessClass.GROUP
    else:
        bits, access_class = mode & 0o7, AccessClass.OTHERS
    return AccessDecision((bits & want) == want, access_class)


def _decide_with_acl(
    credentials: Credentials, group: int, mode: int, want: int, acl: Acl
) -> AccessDecision:
    named = acl.user(credentials.uid)
    if named is not None:
        allowed = (named & acl.mask & want) == want
        return AccessDecision(allowed, AccessClass.NAMED_USER)
    matches: list[tuple[int, AccessClass]] = []
    if group in credentials.groups:
        matches.append((((mode >> 3) & 0o7) & acl.mask, AccessClass.GROUP))
    matches += [
        (bits & acl.mask, AccessClass.NAMED_GROUP)
        for gid, bits in acl.groups
        if gid in credentials.groups
    ]
    for bits, access_class in matches:
        if (bits & want) == want:
            return AccessDecision(True, access_class)
    if matches:
        return AccessDecision(False, matches[0][1])
    return AccessDecision((mode & 0o7 & want) == want, AccessClass.OTHERS)


def format_bits(bits: int) -> str:
    """``5`` → ``r-x``."""
    return "".join(c if bits & b else "-" for b, c in ((4, "r"), (2, "w"), (1, "x")))


def parse_bits(text: str) -> int:
    """``"rw-"``, ``"rw"``, ``"r-x"``, ``"-"`` ou um dígito octal → bits rwx."""
    cleaned = text.strip()
    if len(cleaned) == 1 and cleaned in "01234567":
        return int(cleaned)
    bits = 0
    for char in cleaned:
        flag = {"r": 4, "w": 2, "x": 1, "-": 0}.get(char)
        if flag is None or (flag and bits & flag):
            raise InvalidArgument(
                f"permissões inválidas: {text!r} (use letras rwx, como rw- ou r-x)"
            )
        bits |= flag
    if not cleaned or len(cleaned) > 3:
        raise InvalidArgument(f"permissões inválidas: {text!r} (use rwx, rw-, r-x...)")
    return bits


def format_mode(mode: int, *, directory: bool = False, acl: bool = False) -> str:
    """``0o750`` → ``rwxr-x---`` (com ``d`` na frente para diretórios e ``+``
    no fim quando há ACL, como no ``ls -l``)."""
    letters = "".join(
        symbol if mode & bit else "-"
        for bit, symbol in zip(
            (0o400, 0o200, 0o100, 0o40, 0o20, 0o10, 0o4, 0o2, 0o1),
            "rwxrwxrwx",
            strict=True,
        )
    )
    return ("d" if directory else "-") + letters + ("+" if acl else "")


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
