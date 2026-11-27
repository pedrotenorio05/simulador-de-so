import pytest

from simulador_so.config import FileSystemConfig
from simulador_so.domain.errors import AllocationConflict, InvalidArgument
from simulador_so.filesystem.block_device import BlockDevice, BlockKind


@pytest.fixture
def device() -> BlockDevice:
    return BlockDevice(
        FileSystemConfig(block_size=512, total_blocks=8, reserved_blocks=2)
    )


def test_geometry(device: BlockDevice) -> None:
    assert (device.block_size, device.total_blocks, device.reserved_blocks) == (
        512,
        8,
        2,
    )
    assert device.capacity_bytes == 4096


def test_reserved_blocks_are_metadata_and_the_rest_free(device: BlockDevice) -> None:
    kinds = [block.kind for block in device.blocks()]
    assert kinds == [BlockKind.METADATA] * 2 + [BlockKind.FREE] * 6
    assert device.free_count() == 6


def test_lowest_free_is_deterministic(device: BlockDevice) -> None:
    assert device.lowest_free(3) == [2, 3, 4]
    device._claim(3, BlockKind.DATA, owner=7)
    assert device.lowest_free(3) == [2, 4, 5]


def test_lowest_free_beyond_available_is_a_conflict(device: BlockDevice) -> None:
    with pytest.raises(AllocationConflict):
        device.lowest_free(7)


def test_claim_store_and_release(device: BlockDevice) -> None:
    device._claim(2, BlockKind.DATA, owner=7)
    device._store(2, owner=7, used_bytes=3, data=b"abc")
    info = device.info(2)
    assert (info.kind, info.owner, info.used_bytes, info.data) == (
        BlockKind.DATA,
        7,
        3,
        b"abc",
    )
    assert device.read(2) == b"abc"

    device._release(2, owner=7)
    info = device.info(2)
    assert (info.kind, info.owner, info.used_bytes, info.data) == (
        BlockKind.FREE,
        None,
        0,
        None,
    )


def test_double_allocation_is_rejected(device: BlockDevice) -> None:
    device._claim(2, BlockKind.DATA, owner=7)
    with pytest.raises(AllocationConflict, match="dupla alocação"):
        device._claim(2, BlockKind.INDEX, owner=8)
    assert device.info(2).owner == 7


def test_double_release_is_rejected(device: BlockDevice) -> None:
    with pytest.raises(AllocationConflict, match="dupla liberação"):
        device._release(2, owner=7)


def test_release_by_another_owner_is_rejected(device: BlockDevice) -> None:
    device._claim(2, BlockKind.DATA, owner=7)
    with pytest.raises(AllocationConflict, match="pertence ao inode 7"):
        device._release(2, owner=8)
    assert device.info(2).kind is BlockKind.DATA


def test_metadata_blocks_cannot_be_claimed_or_released(device: BlockDevice) -> None:
    with pytest.raises(AllocationConflict):
        device._claim(0, BlockKind.DATA, owner=7)
    with pytest.raises(AllocationConflict, match="reservado"):
        device._release(0, owner=7)


def test_only_index_and_data_blocks_are_claimable(device: BlockDevice) -> None:
    with pytest.raises(ValueError):
        device._claim(2, BlockKind.METADATA, owner=7)


def test_store_validates_owner_and_capacity(device: BlockDevice) -> None:
    with pytest.raises(AllocationConflict):
        device._store(2, owner=7, used_bytes=1, data=b"x")  # bloco livre
    device._claim(2, BlockKind.DATA, owner=7)
    with pytest.raises(AllocationConflict):
        device._store(2, owner=8, used_bytes=1, data=b"x")
    with pytest.raises(ValueError):
        device._store(2, owner=7, used_bytes=513, data=None)
    with pytest.raises(ValueError):
        device._store(2, owner=7, used_bytes=2, data=b"x")
    device._store(2, owner=7, used_bytes=512, data=None)  # sintético: sem bytes
    assert (device.info(2).used_bytes, device.info(2).data) == (512, None)


@pytest.mark.parametrize("index", [-1, 8, True, 1.0])
def test_out_of_range_indices_are_rejected(device: BlockDevice, index: object) -> None:
    with pytest.raises(InvalidArgument):
        device.info(index)  # type: ignore[arg-type]
