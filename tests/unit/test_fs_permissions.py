"""Permissões aplicadas dentro do sistema de arquivos (§6.7, itens 1 a 3).

A autorização acontece no FS, não na CLI: estes testes chamam o serviço
diretamente, como faria qualquer outra interface.
"""

from collections.abc import Callable

import pytest

from fs_helpers import snapshot
from security_helpers import login, secure_simulator
from simulador_so.app import Simulator
from simulador_so.domain.errors import (
    AuthenticationRequired,
    InvalidArgument,
    PermissionDenied,
)
from simulador_so.filesystem.service import FileSystemService
from simulador_so.security.permissions import DEFAULT_DIRECTORY_MODE, DEFAULT_FILE_MODE

PLAN = "/projeto/plano.txt"


@pytest.fixture
def sim() -> Simulator:
    return secure_simulator()


# --- leitura e escrita pela classe aplicada -------------------------------------


@pytest.mark.parametrize(
    ("user", "can_read", "can_write"),
    [("alice", True, True), ("bob", True, False), ("carol", False, False)],
)
def test_file_access_follows_owner_group_others(
    sim: Simulator, user: str, can_read: bool, can_write: bool
) -> None:
    fs = sim.filesystem
    sim.filesystem.chmod("/projeto", 0o755)  # travessia livre para isolar o arquivo
    login(sim, user)
    if can_read:
        assert fs.read_file(PLAN).content == b"segredo do projeto"
    else:
        with pytest.raises(PermissionDenied, match="leitura"):
            fs.read_file(PLAN)
    if can_write:
        fs.write_file(PLAN, b"novo")
    else:
        with pytest.raises(PermissionDenied, match="escrita"):
            fs.write_file(PLAN, b"novo")


def test_denial_message_names_user_class_and_mode(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o755)
    login(sim, "carol")
    with pytest.raises(PermissionDenied) as error:
        sim.filesystem.read_file(PLAN)
    message = str(error.value)
    assert "carol" in message
    assert "classe aplicada: outros" in message
    assert "-rw-r-----" in message


def test_owner_without_bit_is_denied_even_if_others_have_it(sim: Simulator) -> None:
    sim.filesystem.chmod(PLAN, 0o044)
    login(sim, "alice")
    with pytest.raises(PermissionDenied, match="classe aplicada: dono"):
        sim.filesystem.read_file(PLAN)


# --- diretórios: r lista, x atravessa, w+x cria e remove -----------------------


def test_traversal_requires_execute_on_every_directory(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o754)  # outros: r, sem x
    sim.filesystem.chmod(PLAN, 0o644)  # o arquivo em si seria legível
    login(sim, "carol")
    with pytest.raises(PermissionDenied, match="travessia"):
        sim.filesystem.read_file(PLAN)
    with pytest.raises(PermissionDenied, match="travessia"):
        sim.filesystem.enter_directory("/projeto")


def test_listing_requires_read_on_the_directory(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o751)  # outros: só x
    sim.filesystem.chmod(PLAN, 0o644)
    login(sim, "carol")
    with pytest.raises(PermissionDenied, match="leitura"):
        sim.filesystem.tree("/projeto")
    # sem r ainda dá para usar um nome conhecido, graças ao x
    assert sim.filesystem.read_file(PLAN).content == b"segredo do projeto"


def test_tree_marks_subdirectories_that_cannot_be_listed(sim: Simulator) -> None:
    login(sim, "carol")
    entry = sim.filesystem.tree("/")
    projeto = next(child for child in entry.children if child.name == "projeto")
    assert projeto.denied and projeto.children == ()
    home = next(child for child in entry.children if child.name == "home")
    carol = next(child for child in home.children if child.name == "carol")
    alice = next(child for child in home.children if child.name == "alice")
    assert not carol.denied
    assert alice.denied


@pytest.mark.parametrize(
    "operation",
    [
        lambda fs: fs.create("/projeto/novo.txt", 10),
        lambda fs: fs.mkdir("/projeto/sub"),
        lambda fs: fs.delete(PLAN),
        lambda fs: fs.mkdir("/projeto/a/b", parents=True),
    ],
    ids=["create", "mkdir", "delete", "mkdir-p"],
)
def test_changing_entries_requires_write_and_execute_on_the_parent(
    sim: Simulator, operation: Callable[[FileSystemService], object]
) -> None:
    login(sim, "bob")  # grupo dev: r-x em /projeto
    before = snapshot(sim.filesystem)
    with pytest.raises(PermissionDenied, match="escrita"):
        operation(sim.filesystem)
    assert snapshot(sim.filesystem) == before


def test_group_member_with_write_and_execute_can_create(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o770)
    login(sim, "bob")
    info = sim.filesystem.create("/projeto/bob.txt", 10)
    bob = sim.security.identity.user("bob")
    assert (info.owner, info.group, info.mode) == (
        bob.uid,
        bob.primary_gid,
        DEFAULT_FILE_MODE,
    )


def test_new_directories_belong_to_their_creator(sim: Simulator) -> None:
    login(sim, "alice")
    result = sim.filesystem.mkdir("/home/alice/docs")
    node = sim.filesystem.resolve("/home/alice/docs")
    alice = sim.security.identity.user("alice")
    assert result.created
    assert (node.owner, node.group, node.mode) == (
        alice.uid,
        alice.primary_gid,
        DEFAULT_DIRECTORY_MODE,
    )


def test_home_directories_are_private(sim: Simulator) -> None:
    login(sim, "bob")
    before = snapshot(sim.filesystem)
    with pytest.raises(PermissionDenied):
        sim.filesystem.create("/home/alice/intruso.txt", 1)
    with pytest.raises(PermissionDenied):
        sim.filesystem.tree("/home/alice")
    assert snapshot(sim.filesystem) == before


# --- falhas não alteram o estado -------------------------------------------------


@pytest.mark.parametrize(
    "operation",
    [
        lambda fs: fs.write_file(PLAN, b"x" * 9000),
        lambda fs: fs.delete(PLAN),
        lambda fs: fs.rmdir("/projeto"),
        lambda fs: fs.chmod(PLAN, 0o777),
        lambda fs: fs.chown(PLAN, 1002),
        lambda fs: fs.format(fs.config),
        lambda fs: fs.compact(),
    ],
    ids=["write", "delete", "rmdir", "chmod", "chown", "format", "compact"],
)
def test_denied_operations_leave_state_unchanged(
    sim: Simulator, operation: Callable[[FileSystemService], object]
) -> None:
    sim.filesystem.chmod("/projeto", 0o755)
    login(sim, "carol")
    before = snapshot(sim.filesystem)
    modes = (sim.filesystem.resolve(PLAN).mode, sim.filesystem.resolve(PLAN).owner)
    with pytest.raises(PermissionDenied):
        operation(sim.filesystem)
    assert snapshot(sim.filesystem) == before
    assert (sim.filesystem.resolve(PLAN).mode, sim.filesystem.resolve(PLAN).owner) == (
        modes
    )


def test_anonymous_session_cannot_touch_the_filesystem(sim: Simulator) -> None:
    sim.security.logout()
    fs = sim.filesystem
    before = snapshot(fs)
    for operation in (
        lambda: fs.tree("/"),
        lambda: fs.resolve("/projeto"),
        lambda: fs.read_file(PLAN),
        lambda: fs.create("/x", 1),
        lambda: fs.mkdir("/y"),
        lambda: fs.status(),
    ):
        with pytest.raises(AuthenticationRequired, match="use login"):
            operation()
    assert snapshot(fs) == before


# --- chmod e chown ------------------------------------------------------------------


def test_owner_may_chmod_but_not_chown(sim: Simulator) -> None:
    login(sim, "alice")
    assert sim.filesystem.chmod(PLAN, 0o600) == 0o640
    assert sim.filesystem.resolve(PLAN).mode == 0o600
    with pytest.raises(PermissionDenied, match="administrativo"):
        sim.filesystem.chown(PLAN, sim.security.identity.user("bob").uid)


def test_owner_may_change_group_only_to_a_group_of_their_own(sim: Simulator) -> None:
    identity = sim.security.identity
    dev, carol = identity.group("dev").gid, identity.group("carol").gid
    alice = identity.user("alice")
    sim.filesystem.chown(PLAN, group=alice.primary_gid)
    login(sim, "alice")
    assert sim.filesystem.chown(PLAN, group=dev) == (alice.uid, alice.primary_gid)
    assert sim.filesystem.resolve(PLAN).group == dev
    before = snapshot(sim.filesystem)
    with pytest.raises(PermissionDenied, match="não pertence ao grupo"):
        sim.filesystem.chown(PLAN, group=carol)
    assert snapshot(sim.filesystem) == before
    assert sim.filesystem.resolve(PLAN).group == dev


def test_non_owner_cannot_change_group(sim: Simulator) -> None:
    login(sim, "bob")  # bob é do grupo dev, mas não é o dono
    with pytest.raises(PermissionDenied, match="só o dono"):
        sim.filesystem.chown(PLAN, group=sim.security.identity.group("bob").gid)


def test_non_owner_cannot_chmod(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o755)
    sim.filesystem.chmod(PLAN, 0o666)  # escrita no arquivo não dá direito a chmod
    login(sim, "carol")
    with pytest.raises(PermissionDenied, match="dono"):
        sim.filesystem.chmod(PLAN, 0o777)


def test_chmod_rejects_invalid_modes(sim: Simulator) -> None:
    before = snapshot(sim.filesystem)
    with pytest.raises(InvalidArgument):
        sim.filesystem.chmod(PLAN, 0o1000)
    assert snapshot(sim.filesystem) == before


# --- privilégio administrativo -------------------------------------------------


def test_admin_group_member_has_full_access(sim: Simulator) -> None:
    sim.security.add_user("dora", "senha-da-dora", admin=True)
    sim.filesystem.chmod(PLAN, 0o000)
    sim.security.login("dora", "senha-da-dora")
    assert sim.filesystem.read_file(PLAN).content == b"segredo do projeto"
    sim.filesystem.chown(PLAN, sim.security.identity.user("carol").uid)
    assert sim.filesystem.status().files >= 1


def test_access_denied_events_carry_no_secrets(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o755)
    login(sim, "carol")
    with pytest.raises(PermissionDenied):
        sim.filesystem.read_file(PLAN)
    denied = [e for e in sim.events.history if e.name == "fs/access_denied"]
    assert len(denied) == 1
    assert denied[0].data["user"] == "carol"
    assert denied[0].data["path"] == PLAN
    assert "segredo" not in repr(denied[0].data)
