"""Serviço de segurança: sessão, administração de usuários e auditoria.

Regras:

- a sessão começa autenticada como ``root`` (primeiro boot); ``logout``
  deixa a sessão sem usuário, e então toda operação no FS é recusada;
- criar usuários e grupos, desbloquear contas, trocar a senha de outra
  pessoa, mudar o dono de arquivos e consultar a auditoria exigem privilégio
  administrativo; tentativas sem privilégio são negadas e auditadas;
- ``chmod`` e ``chown`` são autorizados pelo próprio sistema de arquivos
  (dono ou administrador; só administrador), e as negações chegam aqui pelo
  evento ``fs/access_denied``.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from simulador_so.config import SecurityConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    AuthenticationRequired,
    InvalidArgument,
    PermissionDenied,
    SimulatorError,
)
from simulador_so.domain.events import Event, EventBus
from simulador_so.filesystem.block_device import BlockInfo
from simulador_so.filesystem.models import Directory
from simulador_so.filesystem.service import FileInfo, FileSystemService
from simulador_so.security.access import AccessControl
from simulador_so.security.audit import AuditEntry, AuditLog, AuditOutcome
from simulador_so.security.authentication import Authenticator, PasswordHasher, fail
from simulador_so.security.encryption import KeyStore
from simulador_so.security.identity import (
    ADMIN_GROUP,
    ROOT_UID,
    Group,
    IdentityStore,
    User,
    UserInfo,
    validate_principal_name,
)
from simulador_so.security.integrity import Antivirus, IntegrityMonitor, ScanReport
from simulador_so.security.permissions import Credentials, parse_bits, parse_mode

ALLOWED = AuditOutcome.ALLOWED
HOME_ROOT = "/home"
HOME_MODE = 0o700
ANONYMOUS = "anônimo"


@dataclass(frozen=True, slots=True)
class AclListing:
    """ACL de um nó com nomes no lugar dos ids (saída de ``getfacl``)."""

    path: str
    directory: bool
    owner: str
    group: str
    mode: int
    users: tuple[tuple[str, int], ...]
    groups: tuple[tuple[str, int], ...]
    mask: int

    @property
    def extended(self) -> bool:
        return bool(self.users or self.groups)


class SecurityService:
    def __init__(
        self,
        clock: SimulationClock,
        events: EventBus,
        config: SecurityConfig,
        access: AccessControl,
        filesystem: FileSystemService,
        keys: KeyStore,
    ) -> None:
        self._access = access
        self._filesystem = filesystem
        self._keys = keys
        self._integrity = IntegrityMonitor(events, filesystem)
        self._antivirus = Antivirus(filesystem, self._integrity, keys)
        self._identity = IdentityStore()
        self._hasher = PasswordHasher(
            config.pbkdf2_iterations, config.min_password_length
        )
        self._authenticator = Authenticator(self._hasher, config.max_failed_logins)
        self._audit = AuditLog(clock)
        self._events = events
        events.subscribe(self._on_event)
        access.set_user(self.credentials_for(ROOT_UID))

    # --- consultas ---------------------------------------------------------------

    @property
    def identity(self) -> IdentityStore:
        return self._identity

    @property
    def access(self) -> AccessControl:
        return self._access

    @property
    def integrity(self) -> IntegrityMonitor:
        return self._integrity

    @property
    def keys(self) -> KeyStore:
        return self._keys

    def credentials_for(self, uid: int) -> Credentials:
        user = self._identity.user_by_uid(uid)
        return Credentials(
            uid=user.uid,
            gid=user.primary_gid,
            groups=self._identity.group_ids(uid),
            name=user.name,
            is_admin=self._identity.is_admin(uid),
        )

    def current_name(self) -> str:
        user = self._access.user
        return user.name if user else ANONYMOUS

    def whoami(self) -> UserInfo | None:
        user = self._access.user
        return self._identity.info(user.uid) if user else None

    def admin_can_log_in(self) -> bool:
        """Há alguma conta administrativa com senha e sem bloqueio?"""
        return any(
            info.is_admin and info.has_password and not info.locked
            for info in self._identity.users()
        )

    def users(self) -> list[UserInfo]:
        self._require_login()
        return self._identity.users()

    def audit_entries(self) -> tuple[AuditEntry, ...]:
        self._require_admin("consultar a auditoria", "auditoria")
        return self._audit.entries

    # --- sessão ---------------------------------------------------------------

    def login(self, name: str, password: str) -> UserInfo:
        account = self._identity.find_user(name)
        outcome = self._authenticator.check(account, password)
        if not outcome.success:
            self._audit.record(name, "login", name, AuditOutcome.DENIED, outcome.reason)
            if outcome.locked_now:
                self._audit.record(
                    "sistema",
                    "bloqueio de conta",
                    name,
                    AuditOutcome.ALERT,
                    "limite de falhas seguidas atingido",
                )
            raise fail()
        assert account is not None
        self._access.set_user(self.credentials_for(account.uid))
        self._audit.record(name, "login", name, AuditOutcome.ALLOWED)
        return self._identity.info(account.uid)

    def logout(self) -> str:
        name = self.current_name()
        if self._access.user is None:
            raise AuthenticationRequired("não há usuário autenticado")
        self._access.set_user(None)
        self._audit.record(name, "logout", name, AuditOutcome.ALLOWED)
        return name

    def home_of(self, name: str) -> Directory | None:
        """Diretório pessoal do usuário, se existir e ele puder entrar."""
        try:
            return self._filesystem.enter_directory(f"{HOME_ROOT}/{name}")
        except SimulatorError:
            return None

    # --- administração ----------------------------------------------------------

    def add_user(
        self,
        name: str,
        password: str,
        *,
        admin: bool = False,
        groups: Sequence[str] = (),
        home: bool = False,
    ) -> UserInfo:
        """Cria um usuário; valida tudo antes de criar qualquer coisa."""
        self._require_admin("criar usuários", name)
        validate_principal_name(name, "usuário")
        if self._identity.find_user(name) is not None:
            raise InvalidArgument(f"usuário já existe: {name!r}")
        targets = [self._identity.group(g) for g in groups]
        if admin:
            targets.append(self._identity.group(ADMIN_GROUP))
        password_hash = self._hasher.hash(password)  # valida o tamanho mínimo
        if home:
            self._check_home_available(name)

        user = self._identity.add_user(name, password_hash)
        for group in targets:
            self._identity.add_member(user, group)
        if home:
            self._create_home(user)
        self._audit.record(
            self.current_name(),
            "criar usuário",
            name,
            AuditOutcome.ALLOWED,
            "administrador" if admin else "",
        )
        return self._identity.info(user.uid)

    def add_group(self, name: str, members: Sequence[str] = ()) -> Group:
        self._require_admin("criar grupos", name)
        users = [self._identity.user(member) for member in members]
        group = self._identity.add_group(name)
        for user in users:
            self._identity.add_member(user, group)
        self._audit.record(
            self.current_name(), "criar grupo", name, AuditOutcome.ALLOWED
        )
        return group

    def passwd(self, name: str | None, new: str, current: str | None = None) -> str:
        """Troca a senha. A própria: exige a senha atual (se houver uma);
        a de outra pessoa: exige privilégio administrativo."""
        actor = self._require_login()
        target = (
            self._identity.user(name) if name else self._identity.user_by_uid(actor.uid)
        )
        own = target.uid == actor.uid
        if not own:
            self._require_admin("trocar a senha de outro usuário", target.name)
        stored = target.password
        if (
            own
            and stored is not None
            and not actor.is_admin
            and (current is None or not self._hasher.verify(current, stored))
        ):
            self._audit.record(
                actor.name,
                "trocar senha",
                target.name,
                AuditOutcome.DENIED,
                "senha atual incorreta",
            )
            raise PermissionDenied("permissão negada: a senha atual não confere")
        target.password = self._hasher.hash(new)
        self._audit.record(
            actor.name, "trocar senha", target.name, AuditOutcome.ALLOWED
        )
        return target.name

    def unlock(self, name: str) -> None:
        self._require_admin("desbloquear contas", name)
        user = self._identity.user(name)
        user.locked, user.failed_logins = False, 0
        self._audit.record(
            self.current_name(), "desbloquear conta", name, AuditOutcome.ALLOWED
        )

    def chmod(
        self, path: str, mode_text: str, cwd: Directory | None
    ) -> tuple[int, int]:
        mode = parse_mode(mode_text)
        previous = self._filesystem.chmod(path, mode, cwd=cwd)
        self._audit.record(
            self.current_name(),
            "chmod",
            path,
            AuditOutcome.ALLOWED,
            f"{previous:o} → {mode:o}",
        )
        return previous, mode

    def chown(self, path: str, spec: str, cwd: Directory | None) -> tuple[str, str]:
        """``spec``: ``usuario``, ``usuario:grupo`` ou ``:grupo``."""
        user_name, _, group_name = spec.partition(":")
        if not user_name and not group_name:
            raise InvalidArgument("informe o dono, o grupo ou ambos (dono:grupo)")
        uid = self._identity.user(user_name).uid if user_name else None
        gid = self._identity.group(group_name).gid if group_name else None
        self._filesystem.chown(path, uid, gid, cwd=cwd)
        node = self._filesystem.resolve(path, cwd)
        owner = self._identity.user_name(node.owner)
        group = self._identity.group_name(node.group)
        self._audit.record(
            self.current_name(), "chown", path, AuditOutcome.ALLOWED, f"{owner}:{group}"
        )
        return owner, group

    # --- ACL ----------------------------------------------------------------------

    def getfacl(self, path: str, cwd: Directory | None) -> AclListing:
        node = self._filesystem.get_acl(path, cwd=cwd)
        acl = node.acl
        return AclListing(
            path=node.path,
            directory=isinstance(node, Directory),
            owner=self._identity.user_name(node.owner),
            group=self._identity.group_name(node.group),
            mode=node.mode,
            users=tuple((self._identity.user_name(u), b) for u, b in acl.users),
            groups=tuple((self._identity.group_name(g), b) for g, b in acl.groups),
            mask=acl.mask,
        )

    def setfacl(self, path: str, spec: str, cwd: Directory | None) -> AclListing:
        """``spec``: ``u:nome:rwx``, ``g:nome:r-x`` ou ``m::r--`` (máscara)."""
        kind, name, bits_text = _split_acl_spec(spec, with_bits=True)
        bits = parse_bits(bits_text)
        if kind == "mask":
            self._filesystem.set_acl_mask(path, bits, cwd=cwd)
        else:
            principal = self._principal(kind, name)
            self._filesystem.set_acl_entry(path, kind, principal, bits, cwd=cwd)
        return self._acl_changed(path, cwd, f"definir {spec}")

    def setfacl_remove(self, path: str, spec: str, cwd: Directory | None) -> AclListing:
        """``spec``: ``u:nome`` ou ``g:nome``."""
        kind, name, _ = _split_acl_spec(spec, with_bits=False)
        if kind == "mask":
            raise InvalidArgument("a máscara não se remove; use -b para apagar a ACL")
        principal = self._principal(kind, name)
        self._filesystem.remove_acl_entry(path, kind, principal, cwd=cwd)
        return self._acl_changed(path, cwd, f"remover {spec}")

    def setfacl_clear(self, path: str, cwd: Directory | None) -> AclListing:
        self._filesystem.clear_acl(path, cwd=cwd)
        return self._acl_changed(path, cwd, "apagar a ACL")

    def _principal(self, kind: str, name: str) -> int:
        if kind == "user":
            return self._identity.user(name).uid
        return self._identity.group(name).gid

    def _acl_changed(self, path: str, cwd: Directory | None, detail: str) -> AclListing:
        listing = self.getfacl(path, cwd)
        self._audit.record(
            self.current_name(), "setfacl", listing.path, AuditOutcome.ALLOWED, detail
        )
        return listing

    # --- criptografia, blocos brutos e antivírus --------------------------------

    def encrypt_file(self, path: str, cwd: Directory | None) -> FileInfo:
        info = self._filesystem.encrypt_file(path, cwd=cwd)
        self._audit.record(self.current_name(), "cifrar arquivo", info.path, ALLOWED)
        return info

    def decrypt_file(self, path: str, cwd: Directory | None) -> FileInfo:
        info = self._filesystem.decrypt_file(path, cwd=cwd)
        self._audit.record(self.current_name(), "decifrar arquivo", info.path, ALLOWED)
        return info

    def inspect_block(self, index: int) -> BlockInfo:
        info = self._filesystem.inspect_block(index)
        self._audit.record(
            self.current_name(), "inspecionar bloco bruto", f"bloco {index}", ALLOWED
        )
        return info

    def search_blocks(self, text: str) -> list[int]:
        found = self._filesystem.search_blocks(text.encode("utf-8"))
        self._audit.record(
            self.current_name(), "procurar nos blocos brutos", "disco", ALLOWED
        )
        return found

    def corrupt_block(self, index: int, offset: int) -> BlockInfo:
        info = self._filesystem.corrupt_block(index, offset)
        self._audit.record(
            self.current_name(),
            "corromper bloco (simulação)",
            f"bloco {index}",
            ALLOWED,
            f"bit invertido no byte {offset}",
        )
        return info

    def tamper_block(self, index: int, offset: int, text: str | None) -> BlockInfo:
        data = None if text is None else text.encode("utf-8")
        info = self._filesystem.tamper_block(index, offset, data)
        self._audit.record(
            self.current_name(),
            "adulterar bloco (simulação)",
            f"bloco {index}",
            ALLOWED,
            f"bits do byte {offset} invertidos"
            if data is None
            else f"{len(data)} B sobrescritos a partir do byte {offset}",
        )
        return info

    def antivirus_scan(self) -> ScanReport:
        """Varredura completa do disco, em modo núcleo (exige administrador)."""
        self._require_admin("executar o antivírus", "disco")
        with self.kernel("varredura do antivírus"):
            report = self._antivirus.scan()
        for alert in report.alerts:
            blocks = ", ".join(str(b) for b in alert.blocks)
            noun = "bloco" if len(alert.blocks) == 1 else "blocos"
            self.record_alert(
                f"antivírus: {alert.kind.value}", alert.path, f"{noun} {blocks}"
            )
        self._audit.record(
            self.current_name(),
            "varredura do antivírus",
            "disco",
            ALLOWED,
            f"{report.files_scanned} arquivo(s), {len(report.alerts)} alerta(s)",
        )
        return report

    @contextmanager
    def kernel(self, reason: str) -> Iterator[None]:
        """Elevação interna ao modo núcleo, sempre auditada."""
        self._audit.record(
            self.current_name(), "elevação ao modo núcleo", reason, AuditOutcome.ALLOWED
        )
        with self._access.kernel():
            yield

    def record_alert(self, action: str, target: str, detail: str) -> None:
        self._audit.record("sistema", action, target, AuditOutcome.ALERT, detail)

    # --- auxiliares ------------------------------------------------------------------

    def _require_login(self) -> Credentials:
        user = self._access.user
        if user is None:
            raise AuthenticationRequired(
                "nenhum usuário autenticado na sessão (use login)"
            )
        return user

    def _require_admin(self, action: str, target: str) -> Credentials:
        user = self._require_login()
        if not user.is_admin:
            self._audit.record(
                user.name,
                action,
                target,
                AuditOutcome.DENIED,
                "exige privilégio administrativo",
            )
            raise PermissionDenied(
                f"permissão negada: {action} exige privilégio administrativo"
            )
        return user

    def _check_home_available(self, name: str) -> None:
        with self._access.kernel():
            try:
                self._filesystem.resolve(f"{HOME_ROOT}/{name}")
            except SimulatorError:
                return
        raise InvalidArgument(f"{HOME_ROOT}/{name} já existe")

    def _create_home(self, user: User) -> None:
        with self._access.kernel():
            self._filesystem.mkdir(HOME_ROOT, parents=True)
            path = f"{HOME_ROOT}/{user.name}"
            self._filesystem.mkdir(path)
            self._filesystem.chown(path, user.uid, user.primary_gid)
            self._filesystem.chmod(path, HOME_MODE)

    def _on_event(self, event: Event) -> None:
        if event.name != "fs/access_denied":
            return
        data = event.data
        self._audit.record(
            str(data.get("user", "?")),
            "acesso ao sistema de arquivos",
            str(data.get("path", "")) or "sistema de arquivos",
            AuditOutcome.DENIED,
            str(data.get("reason", "")),
        )


_ACL_KINDS = {"u": "user", "user": "user", "g": "group", "group": "group"}
_ACL_KINDS |= {"m": "mask", "mask": "mask"}


def _split_acl_spec(spec: str, *, with_bits: bool) -> tuple[str, str, str]:
    """``u:bob:rw-`` → ``("user", "bob", "rw-")``."""
    parts = spec.split(":")
    expected = 3 if with_bits else 2
    usage = (
        "u:usuário:rwx, g:grupo:rwx ou m::rwx" if with_bits else "u:usuário ou g:grupo"
    )
    if len(parts) != expected or parts[0] not in _ACL_KINDS:
        raise InvalidArgument(f"entrada de ACL inválida: {spec!r} (use {usage})")
    kind = _ACL_KINDS[parts[0]]
    name = parts[1]
    if (kind == "mask") != (name == ""):
        raise InvalidArgument(f"entrada de ACL inválida: {spec!r} (use {usage})")
    return kind, name, parts[2] if with_bits else ""
