import dataclasses
from collections.abc import Callable

import pytest

from fs_helpers import paths, snapshot
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    AlreadyExists,
    DirectoryBusy,
    DirectoryNotEmpty,
    FileSystemError,
    InvalidArgument,
    InvalidPath,
    IsDirectory,
    NotDirectory,
    NotFound,
    SimulatorError,
)
from simulador_so.domain.events import EventBus
from simulador_so.domain.units import KIB
from simulador_so.filesystem.models import ContentMode, Directory
from simulador_so.filesystem.service import DirectoryInfo, FileInfo, FileSystemService


@pytest.fixture
def clock() -> SimulationClock:
    return SimulationClock()


@pytest.fixture
def events(clock: SimulationClock) -> EventBus:
    return EventBus(clock)


@pytest.fixture
def fs(clock: SimulationClock, events: EventBus) -> FileSystemService:
    return FileSystemService(clock, events)


@pytest.fixture
def populated(fs: FileSystemService) -> FileSystemService:
    """/sistema/logs/app.log (10 KiB, sintético) e /sistema/config.ini."""
    fs.mkdir("/sistema/logs", parents=True)
    fs.create("/sistema/logs/app.log", 10 * KIB)
    fs.create("/sistema/config.ini", 0)
    fs.write_file("/sistema/config.ini", b"modo=teste")
    return fs


def test_new_filesystem_contains_only_root(fs: FileSystemService) -> None:
    assert paths(fs) == ["/"]
    assert fs.root.path == "/"
    status = fs.status()
    assert (status.directories, status.files, status.logical_bytes) == (1, 0, 0)
    assert fs.verify_integrity() == []


# --- Testes de aceitação da etapa 1, itens 1 e 3 ----------------------------


def test_creates_nested_file_and_reports_tree(fs: FileSystemService) -> None:
    fs.mkdir("/sistema")
    fs.mkdir("/sistema/logs")
    info = fs.create("/sistema/logs/app.log", 10 * KIB)

    assert info.path == "/sistema/logs/app.log"
    assert info.size == 10 * KIB
    assert info.content_mode is ContentMode.SYNTHETIC
    tree = fs.tree("/")
    sistema = tree.children[0]
    logs = sistema.children[0]
    app_log = logs.children[0]
    assert (sistema.path, logs.path) == ("/sistema", "/sistema/logs")
    assert (app_log.name, app_log.is_directory, app_log.size) == (
        "app.log",
        False,
        10 * KIB,
    )
    assert fs.verify_integrity() == []


def test_rejects_file_with_missing_parent(fs: FileSystemService) -> None:
    with pytest.raises(NotFound, match="não encontrado: /naoexiste"):
        fs.create("/naoexiste/arquivo.txt", 1)
    assert paths(fs) == ["/"]


@pytest.mark.parametrize(
    "operation",
    [
        lambda fs: fs.mkdir("/sistema"),
        lambda fs: fs.mkdir("/sistema/config.ini"),
        lambda fs: fs.create("/sistema", 1),
        lambda fs: fs.create("/sistema/logs/app.log", 1),
    ],
    ids=["dir-dir", "dir-sobre-arquivo", "arquivo-sobre-dir", "arquivo-arquivo"],
)
def test_rejects_name_collisions(
    populated: FileSystemService, operation: Callable[[FileSystemService], object]
) -> None:
    with pytest.raises(AlreadyExists, match="já existe"):
        operation(populated)


# --- mkdir ------------------------------------------------------------------


def test_mkdir_returns_created_directory(fs: FileSystemService) -> None:
    result = fs.mkdir("/dados")
    assert result.created == ("/dados",)
    assert result.target.path == "/dados"
    assert result.target.entries == 0


def test_mkdir_requires_existing_parent_without_p(fs: FileSystemService) -> None:
    with pytest.raises(NotFound):
        fs.mkdir("/a/b")
    assert paths(fs) == ["/"]


def test_mkdir_p_creates_missing_ancestors(fs: FileSystemService) -> None:
    fs.mkdir("/a")
    result = fs.mkdir("/a/b/c", parents=True)
    assert result.created == ("/a/b", "/a/b/c")
    assert paths(fs) == ["/", "/a", "/a/b", "/a/b/c"]


def test_mkdir_p_on_existing_directory_is_a_no_op(fs: FileSystemService) -> None:
    fs.mkdir("/a/b", parents=True)
    before = snapshot(fs)
    result = fs.mkdir("/a/b", parents=True)
    assert result.created == ()
    assert result.target.path == "/a/b"
    assert snapshot(fs) == before


def test_mkdir_p_normalizes_dot_components(fs: FileSystemService) -> None:
    fs.mkdir("/a")
    result = fs.mkdir("/a/./x/./y", parents=True)
    assert result.created == ("/a/x", "/a/x/y")


def test_mkdir_p_follows_existing_parent_references(fs: FileSystemService) -> None:
    fs.mkdir("/a/b", parents=True)
    assert fs.mkdir("/a/b/../c", parents=True).created == ("/a/c",)


def test_mkdir_p_rejects_dotdot_after_missing_component_atomically(
    fs: FileSystemService,
) -> None:
    with pytest.raises(InvalidPath, match="não é suportado"):
        fs.mkdir("/novo/../outro", parents=True)
    assert paths(fs) == ["/"]  # nada foi criado


def test_mkdir_p_with_file_in_the_way(populated: FileSystemService) -> None:
    before = snapshot(populated)
    with pytest.raises(NotDirectory, match=r"/sistema/config\.ini"):
        populated.mkdir("/sistema/config.ini/sub", parents=True)
    with pytest.raises(AlreadyExists, match="não é diretório"):
        populated.mkdir("/sistema/config.ini", parents=True)
    assert snapshot(populated) == before


@pytest.mark.parametrize("path", ["/", ".", "/sistema/.."])
def test_mkdir_of_existing_target_without_name(
    populated: FileSystemService, path: str
) -> None:
    with pytest.raises(AlreadyExists):
        populated.mkdir(path)


def test_relative_operations_use_given_cwd(populated: FileSystemService) -> None:
    logs = populated.resolve_directory("/sistema/logs")
    populated.mkdir("arquivados", cwd=logs)
    populated.create("../novo.txt", 5, cwd=logs)
    assert "/sistema/logs/arquivados" in paths(populated)
    assert "/sistema/novo.txt" in paths(populated)


# --- create -----------------------------------------------------------------


def test_create_allows_empty_files(fs: FileSystemService) -> None:
    info = fs.create("/vazio", 0)
    assert info.size == 0
    assert info.content is None


@pytest.mark.parametrize("size", [-1, 1.5, "10"])
def test_create_rejects_invalid_size(fs: FileSystemService, size: object) -> None:
    with pytest.raises(InvalidArgument):
        fs.create("/x", size)  # type: ignore[arg-type]
    assert paths(fs) == ["/"]


def test_create_rejects_trailing_slash(fs: FileSystemService) -> None:
    with pytest.raises(InvalidPath, match="não pode terminar com '/'"):
        fs.create("/arquivo/", 1)


def test_create_rejects_invalid_names(fs: FileSystemService) -> None:
    with pytest.raises(InvalidPath):
        fs.create("/ nome", 1)


# --- write_file e read_file -------------------------------------------------


def test_write_file_replaces_content_and_size(
    populated: FileSystemService, clock: SimulationClock
) -> None:
    clock.advance(30)
    info, previous = populated.write_file("/sistema/logs/app.log", b"ola")
    assert previous == 10 * KIB
    assert (info.size, info.content, info.content_mode) == (
        3,
        b"ola",
        ContentMode.STORED,
    )
    assert info.modified_at == 30
    assert info.created_at == 0


def test_write_file_accepts_empty_content(populated: FileSystemService) -> None:
    info, _ = populated.write_file("/sistema/config.ini", b"")
    assert (info.size, info.content) == (0, b"")


def test_write_file_requires_existing_file(populated: FileSystemService) -> None:
    with pytest.raises(NotFound):
        populated.write_file("/sistema/novo.txt", b"x")
    with pytest.raises(IsDirectory):
        populated.write_file("/sistema", b"x")


def test_read_file_returns_snapshot(populated: FileSystemService) -> None:
    stored = populated.read_file("/sistema/config.ini")
    synthetic = populated.read_file("/sistema/logs/app.log")
    assert (stored.content, stored.size) == (b"modo=teste", 10)
    assert (synthetic.content, synthetic.size) == (None, 10 * KIB)
    with pytest.raises(dataclasses.FrozenInstanceError):
        stored.size = 0  # type: ignore[misc]


def test_read_file_rejects_directories(populated: FileSystemService) -> None:
    with pytest.raises(IsDirectory):
        populated.read_file("/sistema/logs")


# --- delete e rmdir ---------------------------------------------------------


def test_delete_removes_file(populated: FileSystemService) -> None:
    info = populated.delete("/sistema/logs/app.log")
    assert info.path == "/sistema/logs/app.log"
    assert "/sistema/logs/app.log" not in paths(populated)
    with pytest.raises(NotFound):
        populated.read_file("/sistema/logs/app.log")
    assert populated.verify_integrity() == []


def test_delete_refuses_directories(populated: FileSystemService) -> None:
    with pytest.raises(IsDirectory, match="use rmdir"):
        populated.delete("/sistema/logs")


def test_rmdir_removes_empty_directory(populated: FileSystemService) -> None:
    populated.mkdir("/vazio")
    assert populated.rmdir("/vazio").path == "/vazio"
    assert "/vazio" not in paths(populated)


def test_rmdir_refuses_non_empty_directory(populated: FileSystemService) -> None:
    with pytest.raises(DirectoryNotEmpty, match="contém 2 entradas"):
        populated.rmdir("/sistema")
    with pytest.raises(DirectoryNotEmpty, match="contém 1 entrada"):
        populated.rmdir("/sistema/logs")


def test_rmdir_refuses_files_and_root(populated: FileSystemService) -> None:
    with pytest.raises(NotDirectory, match="use delete"):
        populated.rmdir("/sistema/config.ini")
    with pytest.raises(DirectoryBusy, match="raiz"):
        populated.rmdir("/")


def test_rmdir_refuses_cwd_and_its_ancestors(fs: FileSystemService) -> None:
    fs.mkdir("/a/b", parents=True)
    cwd = fs.resolve_directory("/a/b")
    with pytest.raises(DirectoryBusy, match="em uso"):
        fs.rmdir(".", cwd=cwd)
    with pytest.raises(DirectoryBusy, match="em uso"):
        fs.rmdir("/a", cwd=cwd)  # ancestral do CWD (e não vazio)
    fs.rmdir("/a/b", cwd=fs.root)
    assert paths(fs) == ["/", "/a"]


def test_removed_inodes_are_never_reused(fs: FileSystemService) -> None:
    first = fs.create("/x", 1).inode
    fs.delete("/x")
    second = fs.create("/x", 1).inode
    assert second > first


# --- tree, stat e status ----------------------------------------------------


def test_tree_is_sorted_case_insensitively(fs: FileSystemService) -> None:
    for name in ["beta", "Alfa", "gama", "alfa"]:
        fs.create(f"/{name}", 1)
    assert [entry.name for entry in fs.tree("/").children] == [
        "Alfa",
        "alfa",
        "beta",
        "gama",
    ]


def test_tree_of_file_is_a_single_entry(populated: FileSystemService) -> None:
    entry = populated.tree("/sistema/config.ini")
    assert (entry.is_directory, entry.size, entry.children) == (False, 10, ())


def test_tree_defaults_to_cwd(populated: FileSystemService) -> None:
    logs = populated.resolve_directory("/sistema/logs")
    assert populated.tree(cwd=logs).path == "/sistema/logs"


def test_stat_distinguishes_files_and_directories(
    populated: FileSystemService,
) -> None:
    assert isinstance(populated.stat("/sistema"), DirectoryInfo)
    assert isinstance(populated.stat("/sistema/config.ini"), FileInfo)
    directory = populated.stat("/sistema")
    assert isinstance(directory, DirectoryInfo)
    assert directory.entries == 2


def test_status_counts_tree_and_content_modes(populated: FileSystemService) -> None:
    status = populated.status()
    assert status.directories == 3
    assert status.files == 2
    assert (status.synthetic_files, status.stored_files) == (1, 1)
    assert status.logical_bytes == 10 * KIB + 10


# --- metadados e eventos ----------------------------------------------------


def test_creation_updates_parent_modification_time(
    fs: FileSystemService, clock: SimulationClock
) -> None:
    fs.mkdir("/a")
    clock.advance(5)
    fs.create("/a/x", 1)
    directory = fs.stat("/a")
    assert isinstance(directory, DirectoryInfo)
    assert (directory.created_at, directory.modified_at) == (0, 5)


def test_operations_publish_events_in_order(
    fs: FileSystemService, events: EventBus
) -> None:
    fs.mkdir("/a")
    fs.create("/a/x", 4)
    fs.write_file("/a/x", b"abc")
    fs.read_file("/a/x")
    fs.delete("/a/x")
    fs.rmdir("/a")

    assert [event.name for event in events.history] == [
        "fs/directory_created",
        "fs/file_created",
        "fs/file_written",
        "fs/file_read",
        "fs/file_deleted",
        "fs/directory_removed",
    ]
    created, written = events.history[1], events.history[2]
    assert dict(written.data) == {
        "path": "/a/x",
        "inode": created.data["inode"],
        "size": 3,
        "previous_size": 4,
        "content_mode": "armazenado",
        "data_blocks": created.data["data_blocks"],  # cabe no mesmo bloco
        "overhead_blocks": created.data["overhead_blocks"],
    }


def test_failed_operations_publish_no_events(
    populated: FileSystemService, events: EventBus
) -> None:
    count = len(events)
    for operation in (
        lambda: populated.mkdir("/sistema"),
        lambda: populated.read_file("/nada"),
        lambda: populated.rmdir("/sistema"),
    ):
        with pytest.raises(FileSystemError):
            operation()
    assert len(events) == count


# --- falhas não alteram o estado --------------------------------------------


FAILING_OPERATIONS: list[Callable[[FileSystemService], object]] = [
    lambda fs: fs.mkdir("/sistema"),
    lambda fs: fs.mkdir("/x/y"),
    lambda fs: fs.mkdir("/sistema/config.ini/sub", parents=True),
    lambda fs: fs.mkdir("/novo/../x", parents=True),
    lambda fs: fs.create("/sistema/logs/app.log", 1),
    lambda fs: fs.create("/sistema/novo", -1),
    lambda fs: fs.create("/sistema/novo/", 1),
    lambda fs: fs.write_file("/sistema", b"x"),
    lambda fs: fs.write_file("/sistema/nada", b"x"),
    lambda fs: fs.delete("/sistema/logs"),
    lambda fs: fs.delete("/nada"),
    lambda fs: fs.rmdir("/sistema"),
    lambda fs: fs.rmdir("/"),
    lambda fs: fs.rmdir("/sistema/config.ini"),
]


@pytest.mark.parametrize("operation", FAILING_OPERATIONS)
def test_failed_operation_leaves_tree_unchanged(
    populated: FileSystemService,
    clock: SimulationClock,
    operation: Callable[[FileSystemService], object],
) -> None:
    clock.advance(100)  # qualquer alteração indevida mudaria os carimbos de tempo
    before = snapshot(populated)
    with pytest.raises(SimulatorError):
        operation(populated)
    assert snapshot(populated) == before
    assert populated.verify_integrity() == []


def test_root_is_a_directory(fs: FileSystemService) -> None:
    assert isinstance(fs.root, Directory)
    assert fs.root.is_root
