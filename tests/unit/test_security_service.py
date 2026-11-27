"""Serviço de segurança: sessão, administração, auditoria e modo núcleo."""

from collections.abc import Callable

import pytest

from fs_helpers import snapshot
from security_helpers import PASSWORDS, login, secure_simulator
from simulador_so.app import Simulator
from simulador_so.domain.errors import (
    AuthenticationFailed,
    AuthenticationRequired,
    InvalidArgument,
    PermissionDenied,
    UnknownPrincipal,
)
from simulador_so.security.audit import AuditOutcome
from simulador_so.security.authentication import GENERIC_FAILURE
from simulador_so.security.permissions import KERNEL
from simulador_so.security.service import HOME_MODE, SecurityService


@pytest.fixture
def sim() -> Simulator:
    return secure_simulator()


def as_root(sim: Simulator) -> None:
    """Volta a sessão para root sem passar pelo login (root não tem senha)."""
    sim.security.access.set_user(sim.security.credentials_for(0))


def actions(sim: Simulator) -> list[tuple[str, str, AuditOutcome]]:
    return [(e.actor, e.action, e.outcome) for e in sim.security.audit_entries()]


# --- sessão ---------------------------------------------------------------------


def test_session_starts_as_root_without_password(sim: Simulator) -> None:
    info = sim.security.whoami()
    assert info is not None
    assert (info.name, info.is_admin, info.has_password) == ("root", True, False)


def test_login_switches_credentials_used_by_the_filesystem(sim: Simulator) -> None:
    login(sim, "alice")
    assert sim.security.current_name() == "alice"
    sim.filesystem.create("/home/alice/a.txt", 1)
    alice = sim.security.identity.user("alice").uid
    assert sim.filesystem.resolve("/home/alice/a.txt").owner == alice


def test_logout_leaves_an_anonymous_session(sim: Simulator) -> None:
    login(sim, "bob")
    assert sim.security.logout() == "bob"
    assert sim.security.whoami() is None
    assert sim.security.current_name() == "anônimo"
    with pytest.raises(AuthenticationRequired):
        sim.security.logout()
    with pytest.raises(AuthenticationRequired):
        sim.security.users()


@pytest.mark.parametrize(
    ("name", "password"),
    [("alice", "senha-errada"), ("ninguem", "qualquer-coisa"), ("root", "")],
)
def test_login_failures_look_the_same(sim: Simulator, name: str, password: str) -> None:
    with pytest.raises(AuthenticationFailed) as error:
        sim.security.login(name, password)
    assert str(error.value) == GENERIC_FAILURE
    assert sim.security.current_name() == "root"  # a sessão anterior continua


def test_audit_keeps_the_real_reason_of_each_failure(sim: Simulator) -> None:
    for name, password in (("alice", "senha-errada"), ("ninguem", "x" * 8)):
        with pytest.raises(AuthenticationFailed):
            sim.security.login(name, password)
    reasons = [e.detail for e in sim.security.audit_entries() if e.action == "login"]
    assert reasons == ["senha incorreta", "usuário inexistente"]


def test_lockout_after_repeated_failures_and_admin_unlock(sim: Simulator) -> None:
    for _ in range(3):
        with pytest.raises(AuthenticationFailed):
            sim.security.login("bob", "senha-errada")
    with pytest.raises(AuthenticationFailed):  # até a senha certa é recusada
        login(sim, "bob")
    alerts = [
        e for e in sim.security.audit_entries() if e.outcome is AuditOutcome.ALERT
    ]
    assert [(a.action, a.target) for a in alerts] == [("bloqueio de conta", "bob")]
    sim.security.unlock("bob")
    login(sim, "bob")
    assert sim.security.current_name() == "bob"


def test_only_admins_unlock_accounts(sim: Simulator) -> None:
    login(sim, "alice")
    with pytest.raises(PermissionDenied, match="administrativo"):
        sim.security.unlock("bob")


# --- administração ---------------------------------------------------------------


def test_add_user_with_home_and_groups(sim: Simulator) -> None:
    info = sim.security.add_user("dora", "senha-da-dora", groups=["dev"], home=True)
    assert info.groups == ("dev",)
    home = sim.filesystem.resolve("/home/dora")
    dora = sim.security.identity.user("dora")
    assert (home.owner, home.group, home.mode) == (
        dora.uid,
        dora.primary_gid,
        HOME_MODE,
    )


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"name": "alice"}, InvalidArgument),
        ({"name": "Maiúscula"}, InvalidArgument),
        ({"password": "curta"}, InvalidArgument),
        ({"groups": ["inexistente"]}, UnknownPrincipal),
    ],
    ids=["duplicado", "nome-invalido", "senha-curta", "grupo-inexistente"],
)
def test_add_user_validates_before_creating_anything(
    sim: Simulator, kwargs: dict[str, object], error: type[Exception]
) -> None:
    arguments: dict[str, object] = {"name": "dora", "password": "senha-da-dora"}
    arguments.update(kwargs)
    users_before = sim.security.identity.users()
    fs_before = snapshot(sim.filesystem)
    with pytest.raises(error):
        sim.security.add_user(
            str(arguments["name"]),
            str(arguments["password"]),
            groups=arguments.get("groups", ()),  # type: ignore[arg-type]
            home=True,
        )
    assert sim.security.identity.users() == users_before
    assert snapshot(sim.filesystem) == fs_before


def test_add_user_refuses_an_existing_home(sim: Simulator) -> None:
    sim.filesystem.mkdir("/home/dora")
    with pytest.raises(InvalidArgument, match="já existe"):
        sim.security.add_user("dora", "senha-da-dora", home=True)
    with pytest.raises(UnknownPrincipal):
        sim.security.identity.user("dora")


@pytest.mark.parametrize(
    "operation",
    [
        lambda s: s.add_user("eve", "senha-da-eve"),
        lambda s: s.add_group("hackers"),
        lambda s: s.passwd("alice", "nova-senha-123"),
        lambda s: s.audit_entries(),
        lambda s: s.unlock("alice"),
    ],
    ids=["user_add", "group_add", "passwd-outro", "audit_log", "unlock"],
)
def test_admin_only_operations_are_denied_and_audited(
    sim: Simulator, operation: Callable[[SecurityService], object]
) -> None:
    login(sim, "carol")
    users_before = sim.security.identity.users()
    with pytest.raises(PermissionDenied, match="administrativo"):
        operation(sim.security)
    assert sim.security.identity.users() == users_before
    as_root(sim)
    denied = [e for e in sim.security.audit_entries() if e.actor == "carol"]
    assert denied and denied[-1].outcome is AuditOutcome.DENIED


def test_filesystem_denials_reach_the_audit_log(sim: Simulator) -> None:
    login(sim, "carol")
    with pytest.raises(PermissionDenied):
        sim.filesystem.read_file("/projeto/plano.txt")
    as_root(sim)
    entry = sim.security.audit_entries()[-1]
    assert (entry.actor, entry.target, entry.outcome) == (
        "carol",
        "/projeto",
        AuditOutcome.DENIED,
    )
    assert "travessia" in entry.detail


# --- senhas ---------------------------------------------------------------------


def test_own_password_change_requires_the_current_one(sim: Simulator) -> None:
    login(sim, "alice")
    with pytest.raises(PermissionDenied, match="senha atual"):
        sim.security.passwd(None, "nova-senha-123")
    with pytest.raises(PermissionDenied, match="senha atual"):
        sim.security.passwd(None, "nova-senha-123", current="errada-errada")
    sim.security.passwd(None, "nova-senha-123", current=PASSWORDS["alice"])
    sim.security.logout()
    sim.security.login("alice", "nova-senha-123")


def test_admin_resets_another_password_and_root_sets_its_own(sim: Simulator) -> None:
    sim.security.passwd("bob", "senha-nova-do-bob")
    sim.security.passwd(None, "senha-do-root")  # root ainda não tinha senha
    sim.security.logout()
    sim.security.login("bob", "senha-nova-do-bob")
    sim.security.login("root", "senha-do-root")
    assert sim.security.whoami() is not None


def test_new_password_must_respect_the_minimum_length(sim: Simulator) -> None:
    with pytest.raises(InvalidArgument):
        sim.security.passwd("bob", "curta")
    login(sim, "bob")  # senha antiga continua valendo


def test_admin_can_log_in_reflects_accounts_with_password(sim: Simulator) -> None:
    assert not sim.security.admin_can_log_in()
    sim.security.add_user("dora", "senha-da-dora", admin=True)
    assert sim.security.admin_can_log_in()


def test_passwords_never_leak(sim: Simulator) -> None:
    sim.security.add_user("dora", "senha-ultra-secreta", admin=True)
    sim.security.passwd("dora", "outra-senha-secreta")
    with pytest.raises(AuthenticationFailed):
        sim.security.login("dora", "tentativa-secreta")
    secrets = [*PASSWORDS.values(), "senha-ultra-secreta", "outra-senha-secreta"]
    secrets.append("tentativa-secreta")
    as_root(sim)
    places = [
        repr(sim.security.audit_entries()),
        repr(sim.events.history),
        repr(sim.security.identity.users()),
        repr([sim.security.identity.user(n) for n in ("alice", "bob", "dora")]),
    ]
    for place in places:
        for secret in secrets:
            assert secret not in place


# --- chmod/chown por nome e modo núcleo --------------------------------------------


def test_chown_by_names(sim: Simulator) -> None:
    owner, group = sim.security.chown("/projeto/plano.txt", "carol:dev", None)
    assert (owner, group) == ("carol", "dev")
    assert sim.security.chown("/projeto/plano.txt", ":carol", None) == (
        "carol",
        "carol",
    )
    with pytest.raises(InvalidArgument):
        sim.security.chown("/projeto/plano.txt", ":", None)
    with pytest.raises(UnknownPrincipal):
        sim.security.chown("/projeto/plano.txt", "ninguem", None)


def test_kernel_mode_is_temporary_and_audited(sim: Simulator) -> None:
    login(sim, "carol")
    with sim.security.kernel("varredura de teste"):
        assert sim.filesystem.read_file("/projeto/plano.txt").content
        assert sim.security.current_name() == "carol"
    with pytest.raises(PermissionDenied):
        sim.filesystem.read_file("/projeto/plano.txt")
    as_root(sim)
    assert ("carol", "elevação ao modo núcleo", AuditOutcome.ALLOWED) in actions(sim)


def test_kernel_cannot_be_the_session_user(sim: Simulator) -> None:
    with pytest.raises(ValueError, match="núcleo"):
        sim.security.access.set_user(KERNEL)
