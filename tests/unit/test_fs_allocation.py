"""Sistema de arquivos sobre o disco simulado: alocação indexada pelo serviço."""

import pytest

from fs_helpers import snapshot
from simulador_so.config import FileSystemConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import FileTooLarge, NoSpace, NotFound
from simulador_so.domain.events import EventBus
from simulador_so.domain.units import KIB
from simulador_so.filesystem.block_device import BlockKind
from simulador_so.filesystem.models import ContentMode
from simulador_so.filesystem.service import FileInfo, FileSystemService


def make_fs(block_size: int = 4 * KIB, total_blocks: int = 16) -> FileSystemService:
    clock = SimulationClock()
    config = FileSystemConfig(block_size=block_size, total_blocks=total_blocks)
    return FileSystemService(clock, EventBus(clock), config)


def kinds(fs: FileSystemService) -> list[BlockKind]:
    return [block.kind for block in fs.device.blocks()]


# --- Testes de aceitação da etapa 1 -----------------------------------------


def test_item4_ten_kib_file_with_four_kib_blocks() -> None:
    """3 blocos de dados, 12 KiB alocados, 2 KiB de fragmentação interna; o
    bloco de índice é overhead e não entra na capacidade de dados."""
    fs = make_fs()
    info = fs.create("/app.log", 10 * KIB)

    assert len(info.data_blocks) == 3
    assert info.allocated_bytes == 12 * KIB
    assert info.internal_fragmentation == 2 * KIB
    assert info.last_block_bytes == 2 * KIB
    assert len(info.overhead_blocks) == 1
    assert set(info.overhead_blocks).isdisjoint(info.data_blocks)

    report = fs.disk_report()
    assert (report.data_blocks, report.index_blocks) == (3, 1)
    assert report.allocated_data_bytes == 12 * KIB
    assert report.internal_fragmentation == 2 * KIB
    assert fs.verify_integrity() == []


def test_item5_full_disk_rejects_allocation_without_corrupting_state() -> None:
    fs = make_fs(total_blocks=8)  # 7 blocos alocáveis
    fs.mkdir("/dados")
    fs.create("/dados/a", 12 * KIB)  # 3 dados + 1 índice
    fs.create("/dados/b", 8 * KIB)  # 2 dados + 1 índice -> disco cheio
    assert fs.device.free_count() == 0
    before = snapshot(fs)

    with pytest.raises(NoSpace, match="há 0"):
        fs.create("/dados/c", 1)
    with pytest.raises(NoSpace):
        fs.write_file("/dados/a", b"x" * (16 * KIB))

    assert snapshot(fs) == before
    assert fs.verify_integrity() == []
    with pytest.raises(NotFound):
        fs.stat("/dados/c")  # nenhum arquivo pela metade


def test_item6_delete_releases_every_block() -> None:
    fs = make_fs()
    info = fs.create("/app.log", 10 * KIB)
    owned = set(info.data_blocks) | set(info.overhead_blocks)

    fs.delete("/app.log")

    for index in owned:
        block = fs.device.info(index)
        assert (block.kind, block.owner, block.used_bytes, block.data) == (
            BlockKind.FREE,
            None,
            0,
            None,
        )
    assert fs.device.free_count() == 15
    assert fs.verify_integrity() == []


def test_item8_scattered_free_blocks_are_reused_and_external_fragmentation_na() -> None:
    fs = make_fs(total_blocks=12)
    fs.create("/a", 4 * KIB)  # índice 1, dado 2
    fs.create("/b", 4 * KIB)  # índice 3, dado 4
    fs.create("/c", 4 * KIB)  # índice 5, dado 6
    fs.delete("/a")
    fs.delete("/c")  # livres: 1, 2, 5, 6, 7-11 — dispersos

    info = fs.create("/grande", 16 * KIB)  # 4 dados + 1 índice
    assert info.overhead_blocks == (1,)
    assert info.data_blocks == (2, 5, 6, 7)  # não contíguos

    report = fs.disk_report()
    assert report.external_fragmentation.applicable is False
    assert "não se aplica" in report.external_fragmentation.explanation
    assert report.compaction.needed is False
    assert fs.verify_integrity() == []


# --- conteúdo nos blocos ----------------------------------------------------


def test_stored_content_lives_in_the_data_blocks() -> None:
    fs = make_fs(block_size=512)
    data = bytes(range(256)) * 5  # 1280 B: blocos de 512, 512 e 256
    fs.create("/f", 0)
    info, _ = fs.write_file("/f", data)

    chunks = [fs.device.read(block) for block in info.data_blocks]
    assert chunks == [data[:512], data[512:1024], data[1024:]]
    assert [fs.device.info(b).used_bytes for b in info.data_blocks] == [512, 512, 256]
    assert fs.read_file("/f").content == data


def test_synthetic_files_have_used_bytes_but_no_data() -> None:
    fs = make_fs(block_size=512)
    info = fs.create("/s", 1300)
    used = [fs.device.info(b).used_bytes for b in info.data_blocks]
    assert used == [512, 512, 276]
    assert all(fs.device.read(b) is None for b in info.data_blocks)
    assert fs.read_file("/s").content is None


def test_write_reallocates_growing_and_shrinking() -> None:
    fs = make_fs(block_size=512)
    fs.create("/f", 512)
    first = fs.stat("/f")
    assert isinstance(first, FileInfo)

    grown, _ = fs.write_file("/f", b"a" * 1500)
    assert grown.data_blocks[0] == first.data_blocks[0]  # mantém o bloco existente
    assert len(grown.data_blocks) == 3

    shrunk, _ = fs.write_file("/f", b"b" * 10)
    assert shrunk.data_blocks == (first.data_blocks[0],)
    assert shrunk.overhead_blocks == first.overhead_blocks
    assert fs.device.free_count() == 16 - 1 - 2

    empty, _ = fs.write_file("/f", b"")
    assert (empty.data_blocks, empty.overhead_blocks) == ((), ())
    assert fs.device.free_count() == 15
    assert fs.verify_integrity() == []


def test_failed_write_keeps_previous_content() -> None:
    fs = make_fs(total_blocks=4)  # 3 alocáveis
    fs.create("/f", 0)
    fs.write_file("/f", b"original")
    with pytest.raises(NoSpace):
        fs.write_file("/f", b"x" * (12 * KIB))  # 3 dados; só há 2 livres
    info = fs.read_file("/f")
    assert (info.content, info.content_mode) == (b"original", ContentMode.STORED)


def test_file_too_large_for_single_index_block() -> None:
    fs = make_fs(block_size=512, total_blocks=300)
    assert fs.allocator.max_file_size == 128 * 512
    before = snapshot(fs)
    with pytest.raises(FileTooLarge):
        fs.create("/enorme", 128 * 512 + 1)
    assert snapshot(fs) == before


def test_failed_create_does_not_consume_an_inode() -> None:
    fs = make_fs(total_blocks=3)  # 2 alocáveis
    with pytest.raises(NoSpace):
        fs.create("/a", 8 * KIB)
    first = fs.create("/b", 1).inode
    assert first == 2  # 1 é a raiz; o 2 não foi gasto pela tentativa


def test_empty_file_uses_no_blocks() -> None:
    fs = make_fs()
    info = fs.create("/vazio", 0)
    assert (info.data_blocks, info.overhead_blocks, info.allocated_bytes) == ((), (), 0)
    assert fs.device.free_count() == 15


def test_directories_use_no_blocks() -> None:
    fs = make_fs()
    fs.mkdir("/a/b/c", parents=True)
    assert fs.device.free_count() == 15


def test_file_events_carry_block_numbers() -> None:
    clock = SimulationClock()
    events = EventBus(clock)
    fs = FileSystemService(clock, events, FileSystemConfig(total_blocks=16))
    info = fs.create("/f", 10 * KIB)
    fs.read_file("/f")
    created, read = events.history
    assert created.data["data_blocks"] == info.data_blocks
    assert created.data["overhead_blocks"] == info.overhead_blocks
    assert read.name == "fs/file_read"
    assert read.data["data_blocks"] == info.data_blocks


# --- relatório de disco -----------------------------------------------------


def test_disk_report_counts_and_runs() -> None:
    fs = make_fs(total_blocks=8)
    fs.create("/a", 10 * KIB)
    report = fs.disk_report()

    assert (report.block_size, report.total_blocks, report.capacity_bytes) == (
        4 * KIB,
        8,
        32 * KIB,
    )
    assert (report.metadata_blocks, report.index_blocks) == (1, 1)
    assert (report.data_blocks, report.free_blocks) == (3, 3)
    assert report.free_bytes == 12 * KIB
    assert report.overhead_bytes == 8 * KIB
    assert report.largest_new_file == 8 * KIB  # 3 livres: 1 índice + 2 dados
    runs = [(r.start, r.end, r.kind, r.owner_path) for r in report.runs]
    assert runs == [
        (0, 0, BlockKind.METADATA, None),
        (1, 1, BlockKind.INDEX, "/a"),
        (2, 4, BlockKind.DATA, "/a"),
        (5, 7, BlockKind.FREE, None),
    ]


def test_largest_new_file_respects_strategy_limit() -> None:
    fs = make_fs(block_size=512, total_blocks=1000)
    assert fs.disk_report().largest_new_file == 128 * 512


# --- integridade detecta corrupção ------------------------------------------


def test_integrity_check_detects_leaked_and_double_owned_blocks() -> None:
    fs = make_fs()
    info = fs.create("/a", 4 * KIB)
    fs.device._claim(10, BlockKind.DATA, owner=999)  # bloco órfão
    problems = fs.verify_integrity()
    assert any(
        "bloco 10" in problem and "sem arquivo dono" in problem for problem in problems
    )

    fs.device._release(10, owner=999)
    data_block = info.data_blocks[0]
    fs.device._release(data_block, owner=info.inode)  # arquivo aponta para bloco livre
    problems = fs.verify_integrity()
    assert any(f"bloco {data_block} deveria ser dado" in p for p in problems)


def test_integrity_check_detects_wrong_used_bytes() -> None:
    fs = make_fs(block_size=512)
    info = fs.create("/a", 700)
    fs.device._store(info.data_blocks[1], info.inode, 100, None)
    assert any("esperados 188" in p for p in fs.verify_integrity())


# --- formatação ---------------------------------------------------------------


def test_format_recreates_an_empty_filesystem() -> None:
    clock = SimulationClock()
    events = EventBus(clock)
    fs = FileSystemService(clock, events)
    fs.mkdir("/a")
    fs.create("/a/f", 10 * KIB)

    fs.format(FileSystemConfig(block_size=1 * KIB, total_blocks=32, reserved_blocks=2))

    assert fs.tree("/").children == ()
    assert (fs.device.block_size, fs.device.total_blocks) == (1 * KIB, 32)
    assert kinds(fs)[:3] == [BlockKind.METADATA, BlockKind.METADATA, BlockKind.FREE]
    assert fs.device.free_count() == 30
    assert events.history[-1].name == "fs/formatted"
    assert fs.verify_integrity() == []
