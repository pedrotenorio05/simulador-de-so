import random

import pytest

from simulador_so.domain.errors import (
    DataUnavailable,
    InvalidArgument,
    RebuildNotPossible,
    StorageError,
)
from simulador_so.io.models import Operation
from simulador_so.io.raid import (
    ArrayState,
    DiskState,
    RaidArray,
    RaidLevel,
    UnitRole,
    xor,
)

UNIT = 8


def block(text: str) -> bytes:
    return text.encode().ljust(UNIT, b"\0")


def filled(level: RaidLevel, disks: int = 3, rows: int = 4) -> RaidArray:
    array = RaidArray(level, disks, rows, UNIT)
    for logical in range(array.capacity_blocks):
        array.write(logical, f"b{logical}".encode())
    return array


def roles(array: RaidArray, row: int) -> list[str]:
    labels = []
    for cell in array.layout()[row]:
        labels.append("P" if cell.role is UnitRole.PARITY else f"D{cell.logical}")
    return labels


# --- geometria e mapeamento ----------------------------------------------------


@pytest.mark.parametrize(
    ("level", "disks", "capacity"),
    [(RaidLevel.RAID0, 3, 12), (RaidLevel.RAID1, 3, 4), (RaidLevel.RAID5, 3, 8)],
)
def test_capacity(level: RaidLevel, disks: int, capacity: int) -> None:
    assert RaidArray(level, disks, 4, UNIT).capacity_blocks == capacity


@pytest.mark.parametrize(
    ("level", "disks"),
    [(RaidLevel.RAID0, 1), (RaidLevel.RAID1, 1), (RaidLevel.RAID5, 2)],
)
def test_minimum_number_of_disks(level: RaidLevel, disks: int) -> None:
    with pytest.raises(InvalidArgument, match="exige ao menos"):
        RaidArray(level, disks, 4, UNIT)


def test_raid0_striping_layout() -> None:
    array = RaidArray(RaidLevel.RAID0, 3, 2, UNIT)
    assert [array.locate(b) for b in range(6)] == [
        (0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1),
    ]  # fmt: skip


def test_raid5_parity_rotates_across_disks() -> None:
    array = RaidArray(RaidLevel.RAID5, 3, 4, UNIT)
    assert [array.parity_disk(row) for row in range(4)] == [2, 1, 0, 2]
    assert roles(array, 0) == ["D0", "D1", "P"]
    assert roles(array, 1) == ["D2", "P", "D3"]
    assert roles(array, 2) == ["P", "D4", "D5"]
    assert roles(array, 3) == ["D6", "D7", "P"]


def test_raid5_with_four_disks() -> None:
    array = RaidArray(RaidLevel.RAID5, 4, 4, UNIT)
    assert array.capacity_blocks == 12
    assert roles(array, 0) == ["D0", "D1", "D2", "P"]
    assert roles(array, 1) == ["D3", "D4", "P", "D5"]
    assert array.locate(4) == (1, 1)


@pytest.mark.parametrize("text", ["0", "1", "5", "raid5", "RAID 1"])
def test_level_parsing(text: str) -> None:
    assert RaidLevel.parse(text).value.endswith(text[-1])


def test_unsupported_level() -> None:
    with pytest.raises(InvalidArgument, match="opções: 0, 1, 5"):
        RaidLevel.parse("6")


# --- leitura e gravação normais ------------------------------------------------


@pytest.mark.parametrize("level", list(RaidLevel))
def test_write_then_read_back(level: RaidLevel) -> None:
    array = filled(level)
    for logical in range(array.capacity_blocks):
        assert array.read(logical).data == block(f"b{logical}")
    assert array.scrub() == []


def test_parity_is_xor_of_the_data_units() -> None:
    array = filled(RaidLevel.RAID5)
    for row in range(array.rows):
        data = [array.unit(d, row) for d in array.data_disks(row)]
        assert array.unit(array.parity_disk(row), row) == xor(*data)


def test_raid5_small_write_costs_four_physical_operations() -> None:
    array = RaidArray(RaidLevel.RAID5, 3, 4, UNIT)
    result = array.write(3, b"x")  # faixa 1: dado no disco 2, paridade no disco 1
    assert [(op.operation, op.disk, op.row, op.role) for op in result.physical] == [
        (Operation.READ, 2, 1, UnitRole.DATA),
        (Operation.READ, 1, 1, UnitRole.PARITY),
        (Operation.WRITE, 2, 1, UnitRole.DATA),
        (Operation.WRITE, 1, 1, UnitRole.PARITY),
    ]


def test_raid1_writes_every_mirror_and_reads_one() -> None:
    array = RaidArray(RaidLevel.RAID1, 3, 4, UNIT)
    written = array.write(2, b"copia")
    assert [(op.disk, op.role) for op in written.physical] == [
        (0, UnitRole.DATA), (1, UnitRole.MIRROR), (2, UnitRole.MIRROR),
    ]  # fmt: skip
    read = array.read(2)
    assert [op.disk for op in read.physical] == [0]


def test_data_larger_than_a_block_is_rejected() -> None:
    array = RaidArray(RaidLevel.RAID0, 2, 2, UNIT)
    with pytest.raises(InvalidArgument, match="não cabem"):
        array.write(0, b"x" * (UNIT + 1))


@pytest.mark.parametrize("logical", [-1, 8, True])
def test_blocks_outside_the_array(logical: object) -> None:
    array = RaidArray(RaidLevel.RAID5, 3, 4, UNIT)
    with pytest.raises(InvalidArgument):
        array.read(logical)  # type: ignore[arg-type]


# --- Testes de aceitação da etapa 2, itens 5 a 7 --------------------------------


def test_item5_raid0_loses_availability_after_a_member_fails() -> None:
    array = filled(RaidLevel.RAID0)
    assert array.fail(1) is ArrayState.FAILED
    for logical in (0, 1, 2):  # inclusive blocos que estavam em discos sãos
        with pytest.raises(DataUnavailable, match="RAID 0 falho"):
            array.read(logical)
    with pytest.raises(DataUnavailable):
        array.write(0, b"novo")
    with pytest.raises(RebuildNotPossible, match="não tem redundância"):
        array.rebuild(1)


def test_item6_raid1_keeps_reading_with_one_surviving_copy() -> None:
    array = filled(RaidLevel.RAID1)
    array.fail(0)
    assert array.fail(1) is ArrayState.DEGRADED
    result = array.read(3)
    assert result.data == block("b3")
    assert [op.disk for op in result.physical] == [2]
    array.write(3, b"novo")
    assert array.read(3).data == block("novo")

    assert array.fail(2) is ArrayState.FAILED
    with pytest.raises(DataUnavailable):
        array.read(3)


def test_item7_raid5_rebuilds_with_one_failure() -> None:
    array = filled(RaidLevel.RAID5)
    assert array.fail(0) is ArrayState.DEGRADED
    assert array.unit(0, 0) == bytes(UNIT)  # o conteúdo do membro foi perdido

    result = array.read(0)  # D0 estava no disco 0
    assert result.reconstructed
    assert result.data == block("b0")
    assert sorted(op.disk for op in result.physical) == [1, 2]

    assert array.rebuild(0) == 4
    assert array.state is ArrayState.OPTIMAL
    assert array.unit(0, 0) == block("b0")
    assert array.scrub() == []
    assert all(array.read(b).data == block(f"b{b}") for b in range(8))


def test_item7_raid5_fails_explicitly_with_two_failures() -> None:
    array = filled(RaidLevel.RAID5)
    array.fail(0)
    assert array.fail(2) is ArrayState.FAILED
    for logical in range(array.capacity_blocks):
        with pytest.raises(DataUnavailable, match="discos 0, 2 indisponíveis"):
            array.read(logical)
    with pytest.raises(RebuildNotPossible, match="arranjo está falho"):
        array.rebuild(0)


# --- falha durante gravação e reconstrução ---------------------------------------


def test_writes_in_degraded_mode_survive_the_rebuild() -> None:
    """Falha durante uso: gravações com um disco a menos, depois reconstrução."""
    array = filled(RaidLevel.RAID5)
    array.fail(1)
    # bloco 1 tinha o dado no disco 1 (que falhou); bloco 2 tinha a paridade no 1
    data_lost = array.write(1, b"semdado")
    assert [op.role for op in data_lost.physical][-1] is UnitRole.PARITY
    parity_lost = array.write(2, b"sempar")
    assert [(op.operation, op.role) for op in parity_lost.physical] == [
        (Operation.WRITE, UnitRole.DATA)
    ]
    assert array.read(1).data == block("semdado")  # reconstruído pela paridade

    array.rebuild(1)
    assert array.scrub() == []
    assert array.read(1).data == block("semdado")
    assert array.read(2).data == block("sempar")


def test_second_failure_during_rebuild_interrupts_it() -> None:
    array = filled(RaidLevel.RAID5)
    array.fail(0)
    array.start_rebuild(0)
    assert array.state is ArrayState.REBUILDING
    assert array.disk_state(0) is DiskState.REBUILDING
    assert array.rebuild_step() is False
    assert array.rebuild_progress == (1, 4)

    array.fail(1)
    assert array.state is ArrayState.FAILED
    with pytest.raises(DataUnavailable, match="interrompida na faixa 1"):
        array.rebuild_step()


def test_io_is_refused_while_rebuilding() -> None:
    array = filled(RaidLevel.RAID1)
    array.fail(1)
    array.start_rebuild(1)
    with pytest.raises(StorageError, match="reconstrução do disco 1 em andamento"):
        array.read(0)
    while not array.rebuild_step():
        pass
    assert array.read(0).data == block("b0")


def test_raid1_rebuild_copies_a_surviving_mirror() -> None:
    array = filled(RaidLevel.RAID1)
    array.fail(2)
    array.rebuild(2)
    assert all(array.unit(2, row) == block(f"b{row}") for row in range(4))


@pytest.mark.parametrize(
    ("disk", "message"), [(0, "não está falho"), (9, "não existe")]
)
def test_rebuild_preconditions(disk: int, message: str) -> None:
    array = filled(RaidLevel.RAID5)
    with pytest.raises((RebuildNotPossible, InvalidArgument), match=message):
        array.rebuild(disk)


def test_cannot_fail_the_same_disk_twice() -> None:
    array = filled(RaidLevel.RAID5)
    array.fail(0)
    with pytest.raises(InvalidArgument, match="já está falho"):
        array.fail(0)


def test_scrub_detects_corrupted_parity_and_diverging_mirrors() -> None:
    raid5 = filled(RaidLevel.RAID5)
    raid5._members[2].units[0] = block("lixo")
    assert raid5.scrub() == ["faixa 0: paridade não confere"]
    raid1 = filled(RaidLevel.RAID1)
    raid1._members[1].units[3] = block("lixo")
    assert raid1.scrub() == ["faixa 3: cópias diferentes entre os espelhos"]


def test_physical_operation_counters() -> None:
    array = RaidArray(RaidLevel.RAID5, 3, 4, UNIT)
    array.write(0, b"a")  # lê disco 0 e 2, grava disco 0 e 2
    assert [array.disk_counters(d) for d in range(3)] == [(1, 1), (0, 0), (1, 1)]


# --- propriedade: o arranjo se comporta como um dicionário de blocos -------------


@pytest.mark.parametrize("level", [RaidLevel.RAID1, RaidLevel.RAID5])
@pytest.mark.parametrize("seed", range(10))
def test_random_operations_match_a_reference_dictionary(
    level: RaidLevel, seed: int
) -> None:
    """Gravações, leituras, falhas e reconstruções aleatórias (com semente):
    enquanto o arranjo não estiver falho, todo bloco lido é o último gravado."""
    rng = random.Random(seed)
    array = RaidArray(level, 4, 5, UNIT)
    expected = {b: bytes(UNIT) for b in range(array.capacity_blocks)}
    for _ in range(300):
        action = rng.choices(["write", "read", "fail", "rebuild"], [6, 6, 1, 1])[0]
        logical = rng.randrange(array.capacity_blocks)
        failed = [d for d in range(4) if array.disk_state(d) is DiskState.FAILED]
        if action == "write":
            data = bytes(rng.randrange(256) for _ in range(UNIT))
            array.write(logical, data)
            expected[logical] = data
        elif action == "read":
            assert array.read(logical).data == expected[logical]
        elif action == "fail" and len(failed) < (3 if level is RaidLevel.RAID1 else 1):
            array.fail(rng.choice([d for d in range(4) if d not in failed]))
        elif action == "rebuild" and failed:
            array.rebuild(rng.choice(failed))
        assert array.state is not ArrayState.FAILED
        if array.state is ArrayState.OPTIMAL:
            assert array.scrub() == []
