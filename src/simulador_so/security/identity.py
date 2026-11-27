"""Usuários e grupos.

- ``root`` (uid 0, grupo ``root`` gid 0) existe desde o início e **não tem
  senha**: não há senha padrão. Enquanto ninguém definir uma com ``passwd``,
  não é possível entrar como root por login — só a sessão inicial, que começa
  autenticada como root (como no primeiro boot de um sistema).
- Cada usuário criado recebe um **grupo privado** com o próprio nome e o
  mesmo número (uid = gid, a partir de 1000).
- Grupos criados com ``group_add`` recebem gid a partir de 2000.
- **Administradores** são o root e os membros do grupo ``admin`` (gid 1).

As senhas nunca são guardadas: só o resultado do PBKDF2
(:class:`~simulador_so.security.authentication.PasswordHash`).
"""

import re
from dataclasses import dataclass, field

from simulador_so.domain.errors import InvalidArgument, UnknownPrincipal
from simulador_so.security.authentication import PasswordHash

ROOT_UID = 0
ROOT_GID = 0
ADMIN_GID = 1
ADMIN_GROUP = "admin"
FIRST_USER_ID = 1000
FIRST_GROUP_ID = 2000
MAX_USERS = 999

_NAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def validate_principal_name(name: str, kind: str) -> str:
    if not isinstance(name, str) or not _NAME.match(name):
        raise InvalidArgument(
            f"nome de {kind} inválido: {name!r} (use letras minúsculas, dígitos, "
            "'_' ou '-', começando por letra ou '_', até 32 caracteres)"
        )
    return name


@dataclass(slots=True)
class User:
    uid: int
    name: str
    primary_gid: int
    password: PasswordHash | None = None
    failed_logins: int = 0
    locked: bool = False

    def __repr__(self) -> str:  # nunca expõe o hash
        return f"User(uid={self.uid}, name={self.name!r})"


@dataclass(slots=True)
class Group:
    gid: int
    name: str
    members: set[int] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class UserInfo:
    uid: int
    name: str
    primary_group: str
    groups: tuple[str, ...]
    is_admin: bool
    has_password: bool
    locked: bool


class IdentityStore:
    """Cadastro de usuários e grupos."""

    def __init__(self) -> None:
        self._users: dict[int, User] = {}
        self._groups: dict[int, Group] = {}
        self._next_uid = FIRST_USER_ID
        self._next_gid = FIRST_GROUP_ID
        self._groups[ROOT_GID] = Group(ROOT_GID, "root")
        self._groups[ADMIN_GID] = Group(ADMIN_GID, ADMIN_GROUP)
        self._users[ROOT_UID] = User(ROOT_UID, "root", ROOT_GID)

    # --- consultas ---------------------------------------------------------------

    def find_user(self, name: str) -> User | None:
        return next((u for u in self._users.values() if u.name == name), None)

    def user(self, name: str) -> User:
        user = self.find_user(name)
        if user is None:
            raise UnknownPrincipal(f"usuário inexistente: {name!r}")
        return user

    def user_by_uid(self, uid: int) -> User:
        try:
            return self._users[uid]
        except KeyError:
            raise UnknownPrincipal(f"uid inexistente: {uid}") from None

    def group(self, name: str) -> Group:
        group = next((g for g in self._groups.values() if g.name == name), None)
        if group is None:
            raise UnknownPrincipal(f"grupo inexistente: {name!r}")
        return group

    def user_name(self, uid: int) -> str:
        user = self._users.get(uid)
        return user.name if user else str(uid)

    def group_name(self, gid: int) -> str:
        group = self._groups.get(gid)
        return group.name if group else str(gid)

    def group_ids(self, uid: int) -> frozenset[int]:
        """Grupo primário mais os grupos dos quais o usuário é membro."""
        user = self.user_by_uid(uid)
        extra = {g.gid for g in self._groups.values() if uid in g.members}
        return frozenset({user.primary_gid, *extra})

    def is_admin(self, uid: int) -> bool:
        return uid == ROOT_UID or ADMIN_GID in self.group_ids(uid)

    def info(self, uid: int) -> UserInfo:
        user = self.user_by_uid(uid)
        others = sorted(
            self._groups[g].name for g in self.group_ids(uid) if g != user.primary_gid
        )
        return UserInfo(
            uid=user.uid,
            name=user.name,
            primary_group=self.group_name(user.primary_gid),
            groups=tuple(others),
            is_admin=self.is_admin(uid),
            has_password=user.password is not None,
            locked=user.locked,
        )

    def users(self) -> list[UserInfo]:
        return [self.info(uid) for uid in sorted(self._users)]

    # --- alterações (o serviço de segurança verifica o privilégio antes) ---------

    def add_user(self, name: str, password: PasswordHash | None) -> User:
        validate_principal_name(name, "usuário")
        if self.find_user(name) is not None:
            raise InvalidArgument(f"usuário já existe: {name!r}")
        if any(g.name == name for g in self._groups.values()):
            raise InvalidArgument(f"já existe um grupo chamado {name!r}")
        if len(self._users) > MAX_USERS:
            raise InvalidArgument("limite de usuários atingido")
        uid = self._next_uid
        self._next_uid += 1
        self._groups[uid] = Group(uid, name)
        user = User(uid, name, uid, password)
        self._users[uid] = user
        return user

    def add_group(self, name: str) -> Group:
        validate_principal_name(name, "grupo")
        if any(g.name == name for g in self._groups.values()):
            raise InvalidArgument(f"grupo já existe: {name!r}")
        gid = self._next_gid
        self._next_gid += 1
        group = Group(gid, name)
        self._groups[gid] = group
        return group

    def add_member(self, user: User, group: Group) -> None:
        if group.gid == user.primary_gid:
            return
        group.members.add(user.uid)
