import pytest

from simulador_so.config import FileSystemConfig
from simulador_so.domain.errors import (
    AllocationConflict,
    CompactionNotApplicable,
    FileTooLarge,
    FragmentedSpace,
    NoSpace,
)
from simulador_so.domain.units import KIB
from simulador_so.filesystem.allocation import (
    AllocatedFile,
    ContiguousAllocation,
    Extent,
    IndexedAllocation,
)
from simulador_so.filesystem.block_device import BlockDevice, BlockInfo, BlockKind

BS = 4 * KIB


def make(total_blocks: int = 12) -> ContiguousAllocation:
    config = FileSystemConfig(block_size=BS, total_blocks=total_blocks)
    return ContiguousAllocation(BlockDevice(config))


def state(allocation: ContiguousAllocation) -> list[BlockInfo]:
    return list(allocation.device.blocks())


def owners(allocation: ContiguousAllocation) -> list[int | None]:
    return [block.owner for block in allocation.device.blocks()]


def with_holes() -> tuple[ContiguousAllocation, dict[int, Extent]]:
    """Disco de 12 blocos (0 reservado) com arquivos de 2 blocos 1..5 em
    1-2, 3-4, 5-6, 7-8 e 9-10; os arquivos 2 e 4 são removidos.

    Livres: 3-4, 7-8 e 11 — 5 blocos em 3 trechos, o maior com 2.
    """
    allocation = make()
    extents = {
        owner: allocation.resize(owner, Extent(), 0, 2 * BS) for owner in range(1, 6)
    }
    allocation.release(2, extents.pop(2), 2 * BS)
    allocation.release(4, extents.pop(4), 2 * BS)
    return allocation, extents


# --- disco: trechos livres e movimentação -------------------------------------


def test_free_runs_lists_contiguous_free_stretches() -> None:
    allocation, _ = with_holes()
    assert allocation.device.free_runs() == [(3, 2), (7, 2), (11, 1)]


def test_device_move_transfers_owner_and_content() -> None:
    device = BlockDevice(FileSystemConfig(block_size=512, total_blocks=6))
    device._claim(4, BlockKind.DATA, owner=9)
    device._store(4, 9, 3, b"abc")
    device._move(4, 2)
    assert (device.info(2).owner, device.info(2).data, device.info(2).used_bytes) == (
        9,
        b"abc",
        3,
    )
    assert device.info(4).kind is BlockKind.FREE
    with pytest.raises(AllocationConflict):
        device._move(4, 3)  # origem livre
    device._claim(3, BlockKind.DATA, owner=8)
    with pytest.raises(AllocationConflict):
        device._move(2, 3)  # destino ocupado


# --- alocação ------------------------------------------------------------------


def test_files_get_consecutive_blocks_without_overhead() -> None:
    allocation = make()
    extent = allocation.resize(1, Extent(), 0, 10 * KIB)
    assert extent == Extent(1)
    assert allocation.data_blocks(extent, 10 * KIB) == (1, 2, 3)
    assert allocation.overhead_blocks(extent, 10 * KIB) == ()
    assert allocation.requirement(10 * KIB).total == 3


def test_first_fit_picks_the_first_hole_that_fits() -> None:
    allocation, _ = with_holes()
    assert allocation.resize(10, Extent(), 0, BS) == Extent(3)  # primeiro buraco
    # sobra só o bloco 4 no primeiro buraco: 2 blocos vão para o buraco 7-8
    assert allocation.resize(11, Extent(), 0, 2 * BS) == Extent(7)


def test_grows_in_place_when_following_blocks_are_free() -> None:
    allocation = make()
    extent = allocation.resize(1, Extent(), 0, BS)
    assert allocation.resize(1, extent, BS, 3 * BS) == Extent(1)
    assert owners(allocation)[1:4] == [1, 1, 1]


def test_grows_by_relocating_and_keeps_content() -> None:
    allocation = make()
    a = allocation.resize(1, Extent(), 0, BS)  # bloco 1
    allocation.resize(2, Extent(), 0, BS)  # bloco 2 bloqueia o crescimento de A
    allocation.device._store(1, 1, 3, b"abc")

    moved = allocation.resize(1, a, BS, 3 * BS)
    assert moved == Extent(3)
    assert allocation.device.read(3) == b"abc"  # conteúdo levado junto
    assert allocation.device.info(1).kind is BlockKind.FREE
    assert owners(allocation)[3:6] == [1, 1, 1]


def test_relocation_can_reuse_own_blocks() -> None:
    allocation = make(total_blocks=8)
    allocation.resize(1, Extent(), 0, BS)  # 1
    b = allocation.resize(2, Extent(), 0, 2 * BS)  # 2-3
    allocation.resize(3, Extent(), 0, BS)  # 4
    allocation.release(1, Extent(1), BS)  # livres: 1 e 5-7
    # Crescer B para 4 blocos: o bloco 4 (de C) impede crescer no lugar, e os
    # trechos 1-3 (1 livre + 2 de B) e 5-7 têm só 3 blocos cada. Há 6 blocos
    # utilizáveis no total, então a falha é por fragmentação externa.
    with pytest.raises(FragmentedSpace):
        allocation.resize(2, b, 2 * BS, 4 * BS)
    # Com 3 blocos, o trecho 1-3 (1 livre + 2 próprios) serve.
    assert allocation.resize(2, b, 2 * BS, 3 * BS) == Extent(1)


def test_shrinking_keeps_start_and_releases_tail() -> None:
    allocation = make()
    extent = allocation.resize(1, Extent(), 0, 4 * BS)
    assert allocation.resize(1, extent, 4 * BS, BS + 1) == Extent(1)
    assert owners(allocation)[1:5] == [1, 1, None, None]
    assert allocation.resize(1, Extent(1), BS + 1, 0) == Extent()
    assert allocation.device.free_count() == 11


# --- fragmentação externa (item 7 da aceitação) ---------------------------------


def test_fragmented_space_when_total_is_enough_but_no_hole_fits() -> None:
    allocation, _ = with_holes()
    assert allocation.device.free_count() == 5
    before = state(allocation)
    with pytest.raises(FragmentedSpace, match="maior trecho livre tem 2"):
        allocation.resize(99, Extent(), 0, 3 * BS)  # 3 blocos: total 5, maior 2
    assert state(allocation) == before


def test_plain_no_space_when_total_is_not_enough() -> None:
    allocation, _ = with_holes()
    with pytest.raises(NoSpace) as error:
        allocation.resize(99, Extent(), 0, 6 * BS)
    assert not isinstance(error.value, FragmentedSpace)


def test_external_fragmentation_metrics() -> None:
    allocation, _ = with_holes()
    report = allocation.external_fragmentation()
    assert report.applicable
    assert (report.free_blocks, report.free_runs, report.largest_free_run) == (5, 3, 2)
    assert report.unusable_share == pytest.approx(0.6)
    assert "divididos em 3 trechos" in report.explanation
    assert allocation.compaction_advice().needed
    assert allocation.largest_new_file() == 2 * BS


def test_single_free_run_means_no_external_fragmentation() -> None:
    allocation = make()
    allocation.resize(1, Extent(), 0, 3 * BS)
    report = allocation.external_fragmentation()
    assert (report.free_runs, report.unusable_share) == (1, 0.0)
    assert not allocation.compaction_advice().needed


def test_file_too_large_for_the_disk() -> None:
    allocation = make()
    assert allocation.max_file_size == 11 * BS
    with pytest.raises(FileTooLarge, match="capacidade alocável"):
        allocation.resize(1, Extent(), 0, 11 * BS + 1)


# --- compactação ----------------------------------------------------------------


def test_compaction_packs_files_in_order_and_preserves_content() -> None:
    allocation, extents = with_holes()  # 1: 1-2, 3: 5-6, 5: 9-10
    allocation.device._store(5, 3, 1, b"x")
    allocation.device._store(6, 3, 2, b"yz")
    allocation.device._store(10, 5, 1, b"!")
    files = [AllocatedFile(owner, extent, 2 * BS) for owner, extent in extents.items()]

    moves = allocation.compact(files)

    assert [(m.owner, m.old_blocks, m.new_blocks, m.new_extent) for m in moves] == [
        (3, (5, 6), (3, 4), Extent(3)),
        (5, (9, 10), (5, 6), Extent(5)),
    ]
    assert [allocation.device.read(i) for i in (3, 4, 6)] == [b"x", b"yz", b"!"]
    assert allocation.device.free_runs() == [(7, 5)]
    assert not allocation.compaction_advice().needed
    # o pedido de 3 blocos, que falhava por fragmentação, agora cabe
    assert allocation.resize(99, Extent(), 0, 3 * BS) == Extent(7)


def test_compaction_with_overlapping_source_and_target() -> None:
    allocation = make()
    a = allocation.resize(1, Extent(), 0, BS)  # 1
    b = allocation.resize(2, Extent(), 0, 3 * BS)  # 2-4
    for offset, block in enumerate((2, 3, 4)):
        allocation.device._store(block, 2, 1, bytes([65 + offset]))
    allocation.release(1, a, BS)  # livre: 1

    moves = allocation.compact([AllocatedFile(2, b, 3 * BS)])
    assert moves[0].new_blocks == (1, 2, 3)  # origem 2-4 e destino 1-3 se sobrepõem
    assert [allocation.device.read(i) for i in (1, 2, 3)] == [b"A", b"B", b"C"]
    assert allocation.device.info(4).kind is BlockKind.FREE


def test_compaction_of_compact_disk_moves_nothing() -> None:
    allocation = make()
    a = allocation.resize(1, Extent(), 0, 2 * BS)
    before = state(allocation)
    assert allocation.compact([AllocatedFile(1, a, 2 * BS)]) == []
    assert state(allocation) == before


def test_compaction_ignores_empty_files() -> None:
    allocation = make()
    assert allocation.compact([AllocatedFile(1, Extent(), 0)]) == []


def test_indexed_allocation_refuses_compaction() -> None:
    indexed = IndexedAllocation(BlockDevice(FileSystemConfig(total_blocks=8)))
    with pytest.raises(CompactionNotApplicable, match="não se aplica"):
        indexed.compact([])
