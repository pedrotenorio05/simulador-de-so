import pytest

from simulador_so.config import FileSystemConfig
from simulador_so.domain.errors import FileTooLarge, InvalidArgument, NoSpace
from simulador_so.domain.units import KIB
from simulador_so.filesystem.allocation import (
    POINTER_SIZE,
    Extent,
    IndexedAllocation,
    block_layout,
)
from simulador_so.filesystem.block_device import BlockDevice, BlockInfo, BlockKind

OWNER = 10


def make(block_size: int = 4 * KIB, total_blocks: int = 16) -> IndexedAllocation:
    config = FileSystemConfig(
        block_size=block_size, total_blocks=total_blocks, reserved_blocks=1
    )
    return IndexedAllocation(BlockDevice(config))


def disk_state(allocation: IndexedAllocation) -> list[BlockInfo]:
    return list(allocation.device.blocks())


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, []),
        (1, [1]),
        (4096, [4096]),
        (4097, [4096, 1]),
        (10 * KIB, [4096, 4096, 2048]),
    ],
)
def test_block_layout(size: int, expected: list[int]) -> None:
    assert block_layout(size, 4096) == expected


@pytest.mark.parametrize(
    ("size", "data", "overhead"),
    [(0, 0, 0), (1, 1, 1), (4 * KIB, 1, 1), (10 * KIB, 3, 1)],
)
def test_requirement_counts_index_block_as_overhead(
    size: int, data: int, overhead: int
) -> None:
    requirement = make().requirement(size)
    assert (requirement.data_blocks, requirement.overhead_blocks) == (data, overhead)
    assert requirement.total == data + overhead


def test_ten_kib_file_with_four_kib_blocks() -> None:
    """Aceitação, item 4: 3 blocos de dados e 1 bloco de índice à parte."""
    allocation = make()
    extent = allocation.resize(OWNER, Extent(), 0, 10 * KIB)

    assert extent == Extent(1)  # o índice fica no primeiro bloco livre
    assert allocation.overhead_blocks(extent, 10 * KIB) == (1,)
    assert allocation.data_blocks(extent, 10 * KIB) == (2, 3, 4)
    kinds = [allocation.device.info(i).kind for i in range(1, 5)]
    assert kinds == [BlockKind.INDEX] + [BlockKind.DATA] * 3


def test_pointers_are_stored_inside_the_index_block() -> None:
    allocation = make()
    extent = allocation.resize(OWNER, Extent(), 0, 10 * KIB)
    index = allocation.device.info(1)
    assert index.used_bytes == 3 * POINTER_SIZE
    assert index.data == b"".join(b.to_bytes(4, "big") for b in (2, 3, 4))
    assert extent.anchor == 1


def test_empty_file_occupies_no_blocks() -> None:
    allocation = make()
    assert allocation.resize(OWNER, Extent(), 0, 0) == Extent()
    assert allocation.device.free_count() == 15


def test_growing_keeps_existing_blocks() -> None:
    allocation = make()
    extent = allocation.resize(OWNER, Extent(), 0, 4 * KIB)
    assert allocation.data_blocks(extent, 4 * KIB) == (2,)
    extent = allocation.resize(OWNER, extent, 4 * KIB, 12 * KIB)
    assert extent == Extent(1)
    assert allocation.data_blocks(extent, 12 * KIB) == (2, 3, 4)


def test_shrinking_releases_blocks_from_the_end() -> None:
    allocation = make()
    extent = allocation.resize(OWNER, Extent(), 0, 12 * KIB)
    extent = allocation.resize(OWNER, extent, 12 * KIB, 5000)
    assert allocation.data_blocks(extent, 5000) == (2, 3)
    assert allocation.device.info(4).kind is BlockKind.FREE


def test_shrinking_to_zero_releases_index_block_too() -> None:
    allocation = make()
    extent = allocation.resize(OWNER, Extent(), 0, 8 * KIB)
    assert allocation.resize(OWNER, extent, 8 * KIB, 0) == Extent()
    assert allocation.device.free_count() == 15


def test_release_frees_every_block() -> None:
    allocation = make()
    extent = allocation.resize(OWNER, Extent(), 0, 10 * KIB)
    allocation.release(OWNER, extent, 10 * KIB)
    assert allocation.device.free_count() == 15
    assert all(
        (b.owner, b.data, b.used_bytes) == (None, None, 0)
        for b in allocation.device.blocks()
        if b.kind is BlockKind.FREE
    )


def test_scattered_free_blocks_are_used() -> None:
    """Aceitação, item 8: blocos livres não contíguos atendem um arquivo novo."""
    allocation = make(total_blocks=10)
    a = allocation.resize(1, Extent(), 0, 4 * KIB)  # índice 1, dado 2
    b = allocation.resize(2, Extent(), 0, 4 * KIB)  # índice 3, dado 4
    allocation.resize(3, Extent(), 0, 4 * KIB)  # índice 5, dado 6
    allocation.release(1, a, 4 * KIB)  # libera 1 e 2
    allocation.release(2, b, 4 * KIB)  # libera 3 e 4

    free = [
        blk.index for blk in allocation.device.blocks() if blk.kind is BlockKind.FREE
    ]
    assert free == [1, 2, 3, 4, 7, 8, 9]

    extent = allocation.resize(4, Extent(), 0, 16 * KIB)  # 4 dados + 1 índice
    assert extent == Extent(1)
    assert allocation.data_blocks(extent, 16 * KIB) == (2, 3, 4, 7)
    assert not allocation.external_fragmentation().applicable
    assert not allocation.compaction_advice().needed


def test_no_space_leaves_disk_unchanged() -> None:
    allocation = make(total_blocks=5)  # 4 blocos alocáveis
    extent = allocation.resize(OWNER, Extent(), 0, 4 * KIB)  # usa 2
    before = disk_state(allocation)

    with pytest.raises(NoSpace, match="são necessários 3 blocos livres"):
        allocation.resize(99, Extent(), 0, 8 * KIB)  # 2 dados + 1 índice
    with pytest.raises(NoSpace, match=r"3 blocos livres \(3 de dados\), há 2"):
        allocation.resize(OWNER, extent, 4 * KIB, 16 * KIB)
    assert disk_state(allocation) == before


def test_exact_fit_uses_every_free_block() -> None:
    allocation = make(total_blocks=5)
    allocation.resize(OWNER, Extent(), 0, 12 * KIB)  # 3 dados + 1 índice
    assert allocation.device.free_count() == 0


def test_rewriting_same_size_on_full_disk_needs_no_extra_space() -> None:
    allocation = make(total_blocks=5)
    extent = allocation.resize(OWNER, Extent(), 0, 12 * KIB)
    assert allocation.resize(OWNER, extent, 12 * KIB, 12 * KIB) == extent


def test_max_file_size_is_limited_by_pointers_per_index_block() -> None:
    allocation = make(block_size=512, total_blocks=200)
    assert allocation.pointers_per_index_block == 128
    assert allocation.max_file_size == 128 * 512
    before = disk_state(allocation)
    with pytest.raises(FileTooLarge, match="128 ponteiros"):
        allocation.resize(OWNER, Extent(), 0, 128 * 512 + 1)
    assert disk_state(allocation) == before
    allocation.resize(OWNER, Extent(), 0, 128 * 512)  # limite exato cabe


def test_negative_size_is_rejected() -> None:
    with pytest.raises(InvalidArgument):
        make().resize(OWNER, Extent(), 0, -1)
