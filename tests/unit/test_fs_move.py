"""mv: renomear e mover entradas sem tocar nos blocos (etapa 1)."""

import pytest

from fs_helpers import snapshot
from invariants import check_simulator
from security_helpers import login, secure_simulator
from simulador_so.app import Simulator, build_simulator
from simulador_so.config import SimulatorConfig
from simulador_so.domain.errors import (
    AlreadyExists,
    DirectoryBusy,
    InvalidArgument,
    InvalidPath,
    NotDirectory,
    NotFound,
    PermissionDenied,
)
from simulador_so.domain.units import KIB


@pytest.fixture
def sim() -> Simulator:
    simulator = build_simulator(SimulatorConfig(seed=1))
    fs = simulator.filesystem
    fs.mkdir("/docs/antigos", parents=True)
    fs.create("/docs/a.txt", 5 * KIB)
    fs.create("/docs/c.txt", 0)
    fs.write_file("/docs/c.txt", b"conteudo")
    return simulator


def test_rename_keeps_inode_blocks_and_content(sim: Simulator) -> None:
    fs = sim.filesystem
    before = fs.stat("/docs/a.txt")
    result = fs.move("/docs/a.txt", "/docs/b.txt")
    after = fs.stat("/docs/b.txt")
    assert (result.source, result.destination) == ("/docs/a.txt", "/docs/b.txt")
    assert (after.inode, after.data_blocks) == (before.inode, before.data_blocks)
    with pytest.raises(NotFound):
        fs.stat("/docs/a.txt")
    check_simulator(sim)


def test_move_into_existing_directory_keeps_the_name(sim: Simulator) -> None:
    fs = sim.filesystem
    fs.move("/docs/c.txt", "/docs/antigos")
    assert fs.read_file("/docs/antigos/c.txt").content == b"conteudo"
    fs.move("/docs/antigos/c.txt", "/docs/antigos/../d.txt")  # mover e renomear
    assert fs.read_file("/docs/d.txt").content == b"conteudo"
    check_simulator(sim)


def test_moving_a_directory_carries_its_subtree(sim: Simulator) -> None:
    fs = sim.filesystem
    fs.create("/docs/antigos/x.txt", KIB)
    result = fs.move("/docs/antigos", "/arquivo")
    assert result.directory
    assert fs.stat("/arquivo/x.txt").path == "/arquivo/x.txt"
    assert "antigos" not in fs.root.child("docs").children  # type: ignore[union-attr]
    check_simulator(sim)


def test_move_uses_the_working_directory() -> None:
    sim = build_simulator(SimulatorConfig())
    fs = sim.filesystem
    fs.mkdir("/w")
    cwd = fs.resolve_directory("/w")
    fs.create("a", 0, cwd=cwd)
    fs.move("a", "b", cwd=cwd)
    assert fs.stat("/w/b").path == "/w/b"


@pytest.mark.parametrize(
    ("source", "destination", "error", "message"),
    [
        ("/", "/x", DirectoryBusy, "raiz"),
        ("/docs", "/docs/antigos/sub", InvalidArgument, "dentro dele mesmo"),
        ("/docs", "/docs/antigos", InvalidArgument, "dentro dele mesmo"),
        ("/docs", "/docs", InvalidArgument, "o mesmo"),
        ("/docs/a.txt", "/docs", InvalidArgument, "o mesmo"),
        ("/docs/a.txt", "/docs/c.txt", AlreadyExists, "não sobrescreve"),
        ("/docs/antigos", "/docs/a.txt", AlreadyExists, "não sobrescreve"),
        ("/nada", "/x", NotFound, "/nada"),
        ("/docs/a.txt", "/nada/x", NotFound, "/nada"),
        ("/docs/a.txt", "/docs/c.txt/x", NotDirectory, "c.txt"),
        ("/docs/a.txt", "/docs/novo/", InvalidPath, "terminar com '/'"),
        ("/docs/a.txt", "/docs/ b", InvalidPath, "espaço"),
    ],
)
def test_invalid_moves_change_nothing(
    sim: Simulator,
    source: str,
    destination: str,
    error: type[Exception],
    message: str,
) -> None:
    before = snapshot(sim.filesystem)
    with pytest.raises(error, match=message):
        sim.filesystem.move(source, destination)
    assert snapshot(sim.filesystem) == before


def test_name_clash_inside_target_directory(sim: Simulator) -> None:
    fs = sim.filesystem
    fs.create("/docs/antigos/a.txt", 0)
    with pytest.raises(AlreadyExists, match=r"/docs/antigos/a\.txt"):
        fs.move("/docs/a.txt", "/docs/antigos")


def test_move_publishes_an_event(sim: Simulator) -> None:
    seen = []
    sim.events.subscribe(seen.append)
    fs = sim.filesystem
    fs.move("/docs/a.txt", "/docs/b.txt")
    [event] = [e for e in seen if e.name == "fs/node_moved"]
    assert event.data["previous"] == "/docs/a.txt"
    assert event.data["path"] == "/docs/b.txt"


def test_encrypted_file_stays_readable_after_move() -> None:
    sim = secure_simulator()
    fs = sim.filesystem
    fs.encrypt_file("/projeto/plano.txt")
    fs.move("/projeto/plano.txt", "/projeto/plano-v2.txt")
    assert fs.read_file("/projeto/plano-v2.txt").content == b"segredo do projeto"
    check_simulator(sim)


# --- permissões: w+x na origem e no destino --------------------------------


def test_moving_requires_write_on_source_directory() -> None:
    sim = secure_simulator()
    sim.filesystem.chmod("/projeto", 0o755)
    login(sim, "bob")  # bob é do grupo dev, mas /projeto não dá w ao grupo
    with pytest.raises(PermissionDenied, match=r"escrita.*em /projeto"):
        sim.filesystem.move("/projeto/plano.txt", "/home/bob/plano.txt")


def test_moving_requires_write_on_destination_directory() -> None:
    sim = secure_simulator()
    sim.filesystem.chmod("/home/bob", 0o711)  # outros atravessam, mas não escrevem
    login(sim, "alice")
    with pytest.raises(
        PermissionDenied, match=r"escrita e execução \(travessia\) em /home/bob"
    ):
        sim.filesystem.move("/projeto/plano.txt", "/home/bob/plano.txt")
    sim.filesystem.move("/projeto/plano.txt", "/home/alice/plano.txt")
    assert sim.filesystem.stat("/home/alice/plano.txt").owner != 0
    check_simulator(sim)
