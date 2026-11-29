"""Serviço de E/S: fila, cabeça, histórico e integração com o FS por eventos."""

import pytest

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import (
    AllocationMethod,
    FileSystemConfig,
    IOConfig,
    SimulatorConfig,
)
from simulador_so.domain.errors import ConfigurationError, InvalidArgument
from simulador_so.domain.units import KIB
from simulador_so.io.models import Direction, Operation, SchedulingAlgorithm


def make(
    *,
    blocks: int = 200,
    allocation: AllocationMethod = AllocationMethod.INDEXED,
    io: IOConfig | None = None,
) -> Simulator:
    """Disco de 200 blocos e 200 trilhas: bloco N fica na trilha N."""
    return build_simulator(
        SimulatorConfig(
            filesystem=FileSystemConfig(total_blocks=blocks, allocation=allocation),
            io=io or IOConfig(),
        )
    )


def ops(simulator: Simulator) -> list[tuple[Operation, int | None, str]]:
    return [(r.operation, r.block, r.origin) for r in simulator.io.pending]


# --- Teste de aceitação da etapa 2, item 1 ------------------------------------


def test_item1_file_write_and_read_generate_traceable_requests() -> None:
    simulator = make()
    fs = simulator.filesystem
    fs.create("/f", 0)
    info, _ = fs.write_file("/f", b"x" * (10 * KIB))  # índice + 3 dados
    fs.read_file("/f")

    blocks = [*info.overhead_blocks, *info.data_blocks]
    writes = [(Operation.WRITE, b, "fs:/f (gravação)") for b in blocks]
    reads = [(Operation.READ, b, "fs:/f (leitura)") for b in blocks]
    assert ops(simulator) == writes + reads
    assert [r.track for r in simulator.io.pending] == blocks * 2  # bloco N → trilha N
    assert len({r.id for r in simulator.io.pending}) == 8


def test_creating_a_synthetic_file_only_writes_its_index_block() -> None:
    simulator = make()
    info = simulator.filesystem.create("/s", 10 * KIB)
    assert ops(simulator) == [
        (Operation.WRITE, info.overhead_blocks[0], "fs:/s (criação)")
    ]


def test_contiguous_creation_generates_no_io() -> None:
    simulator = make(allocation=AllocationMethod.CONTIGUOUS)
    simulator.filesystem.create("/s", 10 * KIB)
    assert simulator.io.pending == ()


def test_metadata_only_operations_generate_no_io() -> None:
    simulator = make()
    fs = simulator.filesystem
    fs.mkdir("/a")
    fs.create("/a/f", 0)
    fs.stat("/a/f")
    fs.delete("/a/f")
    fs.rmdir("/a")
    assert simulator.io.pending == ()


def test_compaction_reads_old_and_writes_new_blocks() -> None:
    simulator = make(allocation=AllocationMethod.CONTIGUOUS)
    fs = simulator.filesystem
    fs.create("/a", 4 * KIB)  # bloco 1
    fs.create("/b", 8 * KIB)  # blocos 2-3
    fs.delete("/a")
    fs.compact()  # /b: 2-3 → 1-2
    assert ops(simulator) == [
        (Operation.READ, 2, "fs:/b (compactação)"),
        (Operation.WRITE, 1, "fs:/b (compactação)"),
        (Operation.READ, 3, "fs:/b (compactação)"),
        (Operation.WRITE, 2, "fs:/b (compactação)"),
    ]


def test_formatting_discards_pending_requests() -> None:
    simulator = make()
    simulator.filesystem.create("/f", 1)
    assert simulator.io.pending
    simulator.format_filesystem(FileSystemConfig(total_blocks=64))
    assert simulator.io.pending == ()
    assert simulator.io.status().total_blocks == 64


def test_block_to_track_follows_current_disk_geometry() -> None:
    simulator = make(blocks=1024)
    assert simulator.io.track_of_block(512) == 100
    simulator.format_filesystem(FileSystemConfig(total_blocks=400))
    assert simulator.io.track_of_block(200) == 100


# --- fila e atendimento -----------------------------------------------------------


def test_manual_requests_by_track_and_by_block() -> None:
    simulator = make(blocks=1024)
    by_track = simulator.io.submit(Operation.READ, track=37)
    by_block = simulator.io.submit(Operation.WRITE, block=512)
    assert (by_track.track, by_track.block, by_track.origin) == (37, None, "manual")
    assert (by_block.track, by_block.block) == (100, 512)
    assert by_block.size == 4 * KIB
    assert by_block.id == by_track.id + 1


def test_requests_carry_the_logical_arrival_time() -> None:
    simulator = make()
    simulator.clock.advance(25)
    assert simulator.io.submit(Operation.READ, track=1).arrival_time == 25


@pytest.mark.parametrize(
    "kwargs",
    [{}, {"track": 1, "block": 1}, {"track": 200}, {"block": 200}, {"block": -1}],
)
def test_invalid_submissions_are_rejected(kwargs: dict[str, int]) -> None:
    simulator = make()
    with pytest.raises(InvalidArgument):
        simulator.io.submit(Operation.READ, **kwargs)
    assert simulator.io.pending == ()


def test_schedule_serves_everything_and_moves_the_head() -> None:
    simulator = make()
    io = simulator.io
    for track in (98, 183, 37, 122, 14):
        io.submit(Operation.READ, track=track)

    result = io.schedule(SchedulingAlgorithm.SSTF, head=53)

    assert result.total_distance == 208
    assert io.pending == ()
    assert (io.disk.head, io.disk.direction) == (183, Direction.UP)
    status = io.status()
    assert (status.batches, status.served, status.total_distance) == (1, 5, 208)
    names = [event.name for event in simulator.events.history[-6:]]
    # o lote e, em seguida, a conclusão de cada requisição (anunciada pelo
    # driver de disco, para quem espera por ela)
    assert names == ["io/scheduled"] + ["io/request_completed"] * 5


def test_scan_leaves_the_head_reversed() -> None:
    simulator = make()
    for track in (98, 37):
        simulator.io.submit(Operation.READ, track=track)
    result = simulator.io.schedule(
        SchedulingAlgorithm.SCAN, head=53, direction=Direction.UP
    )
    assert result.path == (53, 98, 199, 37)
    assert simulator.io.disk.direction is Direction.DOWN


def test_default_algorithm_comes_from_configuration() -> None:
    simulator = make(io=IOConfig(algorithm=SchedulingAlgorithm.SSTF, initial_head=53))
    for track in (98, 183, 37, 122, 14):
        simulator.io.submit(Operation.READ, track=track)
    assert simulator.io.schedule().total_distance == 208


def test_preview_and_compare_change_nothing() -> None:
    simulator = make(io=IOConfig(initial_head=53))
    for track in (98, 183, 37, 122, 14):
        simulator.io.submit(Operation.READ, track=track)
    pending = simulator.io.pending

    results = simulator.io.compare()
    assert [r.algorithm for r in results] == list(SchedulingAlgorithm)
    assert [r.total_distance for r in results] == [469, 208, 331, 382]
    assert simulator.io.compare(head=0)[0].start_head == 0
    assert simulator.io.pending == pending
    assert simulator.io.disk.head == 53
    assert simulator.io.history == ()


def test_scheduling_an_empty_queue_is_harmless() -> None:
    simulator = make(io=IOConfig(initial_head=10))
    result = simulator.io.schedule()
    assert (result.served, simulator.io.disk.head) == ((), 10)


def test_invalid_head_leaves_queue_and_head_untouched() -> None:
    simulator = make(io=IOConfig(initial_head=10))
    simulator.io.submit(Operation.READ, track=5)
    with pytest.raises(InvalidArgument):
        simulator.io.schedule(head=500)
    assert len(simulator.io.pending) == 1
    assert simulator.io.disk.head == 10


def test_clear_discards_the_queue() -> None:
    simulator = make()
    simulator.io.submit(Operation.READ, track=5)
    assert simulator.io.clear() == 1
    assert simulator.io.pending == ()


def test_same_block_requests_keep_arrival_order_in_every_algorithm() -> None:
    """Uma leitura nunca passa à frente de uma gravação anterior no mesmo
    bloco: ficam na mesma trilha, e empates seguem a ordem de chegada."""
    for algorithm in SchedulingAlgorithm:
        simulator = make()
        io = simulator.io
        io.submit(Operation.WRITE, block=50)
        io.submit(Operation.READ, track=150)
        io.submit(Operation.READ, block=50)
        served = io.schedule(algorithm, head=100).served
        same_block = [r.operation for r in served if r.block == 50]
        assert same_block == [Operation.WRITE, Operation.READ], algorithm


@pytest.mark.parametrize(
    "kwargs",
    [{"tracks": 0}, {"tracks": 100, "initial_head": 100}, {"initial_head": -1}],
)
def test_invalid_io_configuration(kwargs: dict[str, int]) -> None:
    with pytest.raises(ConfigurationError):
        IOConfig(**kwargs)
