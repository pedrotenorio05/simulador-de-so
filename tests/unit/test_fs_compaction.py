"""Sistema de arquivos com alocação contígua: fragmentação externa e compactação."""

import pytest

from fs_helpers import snapshot
from simulador_so.config import AllocationMethod, FileSystemConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    CompactionNotApplicable,
    ConfigurationError,
    FragmentedSpace,
)
from simulador_so.domain.events import EventBus
from simulador_so.domain.units import KIB
from simulador_so.filesystem.service import FileInfo, FileSystemService

BS = 4 * KIB


def contiguous_fs(total_blocks: int = 12) -> tuple[FileSystemService, EventBus]:
    clock = SimulationClock()
    events = EventBus(clock)
    config = FileSystemConfig(
        block_size=BS, total_blocks=total_blocks, allocation=AllocationMethod.CONTIGUOUS
    )
    return FileSystemService(clock, events, config), events


def fragmented() -> tuple[FileSystemService, EventBus]:
    """/a=1-2, /c=5-6, /e=9-10; livres 3-4, 7-8 e 11 (5 blocos, maior trecho 2)."""
    fs, events = contiguous_fs()
    for name in "abcde":
        fs.create(f"/{name}", 2 * BS)
    fs.delete("/b")
    fs.delete("/d")
    return fs, events


def blocks_of(fs: FileSystemService, path: str) -> tuple[int, ...]:
    info = fs.stat(path)
    assert isinstance(info, FileInfo)
    return info.data_blocks


# --- Teste de aceitação da etapa 1, item 7 ------------------------------------


def test_item7_external_fragmentation_then_compaction() -> None:
    fs, events = fragmented()

    # a condição de fragmentação externa: espaço total suficiente, sem trecho
    report = fs.disk_report().external_fragmentation
    assert report.applicable
    assert (report.free_blocks, report.free_runs, report.largest_free_run) == (5, 3, 2)
    before = snapshot(fs)
    with pytest.raises(FragmentedSpace, match="há 5 livres no total"):
        fs.create("/grande", 3 * BS)
    assert snapshot(fs) == before
    assert fs.disk_report().compaction.needed

    # compactar e verificar os novos endereços
    result = fs.compact()
    assert [(m.path, m.old_blocks, m.new_blocks) for m in result.moved] == [
        ("/c", (5, 6), (3, 4)),
        ("/e", (9, 10), (5, 6)),
    ]
    assert result.blocks_moved == 4
    assert (blocks_of(fs, "/a"), blocks_of(fs, "/c"), blocks_of(fs, "/e")) == (
        (1, 2),
        (3, 4),
        (5, 6),
    )
    assert (result.before.free_runs, result.after.free_runs) == (3, 1)
    assert result.after.largest_free_run == 5
    assert events.history[-1].name == "fs/compacted"
    assert fs.verify_integrity() == []

    # o pedido que falhava agora cabe
    assert fs.create("/grande", 3 * BS).data_blocks == (7, 8, 9)


def test_compaction_preserves_stored_content() -> None:
    fs, _ = contiguous_fs()
    fs.create("/a", BS)
    fs.create("/b", 0)
    fs.write_file("/b", b"primeiro bloco".ljust(BS, b".") + b"segundo")
    fs.delete("/a")  # abre um buraco antes de /b

    result = fs.compact()

    assert result.moved[0].new_blocks == (1, 2)
    assert fs.read_file("/b").content == b"primeiro bloco".ljust(BS, b".") + b"segundo"
    assert fs.verify_integrity() == []


def test_compaction_of_compact_disk_changes_nothing() -> None:
    fs, _ = contiguous_fs()
    fs.create("/a", 2 * BS)
    before = snapshot(fs)
    result = fs.compact()
    assert result.moved == ()
    assert snapshot(fs) == before


def test_write_relocates_file_when_it_cannot_grow_in_place() -> None:
    fs, _ = contiguous_fs()
    fs.create("/a", BS)  # 1
    fs.create("/b", BS)  # 2: impede /a de crescer no lugar
    fs.write_file("/a", b"x" * (3 * BS))
    assert blocks_of(fs, "/a") == (3, 4, 5)
    assert fs.read_file("/a").content == b"x" * (3 * BS)
    assert fs.verify_integrity() == []


def test_failed_write_by_fragmentation_keeps_old_content() -> None:
    fs, _ = fragmented()
    fs.write_file("/a", b"original")  # encolhe para 1 bloco: livres 2-4, 7-8, 11
    before = snapshot(fs)
    with pytest.raises(FragmentedSpace):
        fs.write_file("/a", b"y" * (5 * BS))
    assert snapshot(fs) == before
    assert fs.read_file("/a").content == b"original"


def test_indexed_filesystem_refuses_compaction() -> None:
    clock = SimulationClock()
    fs = FileSystemService(clock, EventBus(clock))
    before = snapshot(fs)
    with pytest.raises(CompactionNotApplicable):
        fs.compact()
    assert snapshot(fs) == before


def test_format_switches_strategy() -> None:
    clock = SimulationClock()
    fs = FileSystemService(clock, EventBus(clock))
    assert fs.disk_report().strategy == "indexada"
    fs.format(FileSystemConfig(total_blocks=16, allocation=AllocationMethod.CONTIGUOUS))
    assert fs.disk_report().strategy == "contígua"
    assert fs.create("/x", 10 * KIB).overhead_blocks == ()


@pytest.mark.parametrize(
    ("text", "method"),
    [
        ("indexada", AllocationMethod.INDEXED),
        ("contigua", AllocationMethod.CONTIGUOUS),
        ("Contígua", AllocationMethod.CONTIGUOUS),
    ],
)
def test_allocation_method_parsing(text: str, method: AllocationMethod) -> None:
    assert AllocationMethod.parse(text) is method


def test_unknown_allocation_method() -> None:
    with pytest.raises(ConfigurationError, match="opções: indexada, contigua"):
        AllocationMethod.parse("encadeada")
    with pytest.raises(ConfigurationError):
        FileSystemConfig(allocation="contigua")  # type: ignore[arg-type]
