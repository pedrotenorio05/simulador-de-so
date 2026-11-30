"""Processos integrados à E/S e à memória (§8.2, 8.3, 9; §8.7, itens 2, 3 e 6)."""

import pytest

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import IOConfig, ProcessConfig, SimulatorConfig, paged_memory
from simulador_so.domain.errors import (
    InsufficientContiguousMemory,
    InvalidArgument,
    SimulationStalled,
)
from simulador_so.domain.units import KIB
from simulador_so.io.models import Operation, SchedulingAlgorithm
from simulador_so.processes.models import (
    PageReference,
    ProcessKind,
    ProcessState,
    Syscall,
)
from simulador_so.processes.service import ProcessManager

READ, WRITE = Operation.READ, Operation.WRITE


def simulator(
    quantum: int = 3,
    frames: int = 4,
    algorithm: SchedulingAlgorithm = SchedulingAlgorithm.FCFS,
) -> Simulator:
    return build_simulator(
        SimulatorConfig(
            process=ProcessConfig(quantum=quantum),
            memory=paged_memory(4 * KIB, frames),
            io=IOConfig(algorithm=algorithm),
        )
    )


def refs(text: str) -> tuple[PageReference, ...]:
    return tuple(
        PageReference(int(t.rstrip("w")), t.endswith("w")) for t in text.split()
    )


def intervals(sim: Simulator, pid: int) -> list[tuple[str, int, int]]:
    return [
        (i.state.value, i.start, i.end) for i in sim.processes.process(pid).intervals
    ]


# --- item 2: syscall bloqueia e gera E/S -----------------------------------------


def test_syscall_blocks_at_the_configured_tick_and_submits_io() -> None:
    sim = simulator()
    sim.processes.create("A", 5, syscalls=[Syscall(2, READ, track=60)])
    sim.processes.run(ticks=2)
    info = sim.processes.process(1)
    assert (info.state, info.cpu_used, info.block_reason) == (
        ProcessState.BLOCKED,
        2,
        "E/S #1",
    )
    [request] = sim.io.pending
    assert (request.operation, request.track, request.arrival_time) == (READ, 60, 2)
    assert request.origin == "P1 (A): syscall"


def test_block_syscall_maps_through_the_filesystem_geometry() -> None:
    sim = simulator()
    sim.processes.create("A", 3, syscalls=[Syscall(1, WRITE, block=512)])
    sim.processes.run(ticks=1)
    assert sim.io.pending[0].track == sim.io.track_of_block(512) == 100


# --- item 3: fim da E/S desbloqueia e reinsere na fila ---------------------------


def test_io_completion_time_comes_from_the_disk_model() -> None:
    """Cabeça em 0; trilha 60: ⌈60/20⌉ + 1 = 4 ms de atendimento."""
    sim = simulator()
    sim.processes.create("A", 4, syscalls=[Syscall(1, READ, track=60)])
    sim.processes.run()
    assert intervals(sim, 1) == [
        ("EXECUTANDO", 0, 1),
        ("BLOQUEADO", 1, 5),  # despachada no tick 1, concluída em 1 + 4
        ("EXECUTANDO", 5, 8),
    ]
    [served] = sim.processes._driver.served  # type: ignore[union-attr]
    assert (served.start, served.distance, served.completes_at) == (1, 60, 5)
    assert sim.processes.metrics().processes[0].blocked == 4


def test_unblocked_process_goes_to_the_tail_of_its_queue() -> None:
    sim = simulator(quantum=10)
    sim.processes.create("A", 3, syscalls=[Syscall(1, READ, track=20)])  # 2 ms
    sim.processes.create("B", 6)
    sim.processes.create("C", 6, arrival=2)
    sim.processes.run(until=4)
    # A bloqueou em 1 e desbloqueia no tick que começa em 3, atrás de C, que
    # chegou em 2; B continua executando (quantum de 10 ms)
    assert sim.processes.ready_queues()[3] == (3, 1)


def test_disk_serves_one_request_at_a_time_in_algorithm_order() -> None:
    sim = simulator(quantum=10, algorithm=SchedulingAlgorithm.SSTF)
    manager = sim.processes
    manager.create("A", 2, syscalls=[Syscall(1, READ, track=100)])
    manager.create("B", 2, syscalls=[Syscall(1, READ, track=180)])
    manager.create("C", 2, syscalls=[Syscall(1, READ, track=110)])
    manager.run()
    served = [
        (d.request.track, d.start, d.completes_at) for d in manager._driver.served
    ]  # type: ignore[union-attr]
    # A pede em 1 e é atendida logo; B (2) e C (3) esperam. Da trilha 100, o
    # SSTF prefere a 110 (C) à 180 (B), mesmo B tendo pedido antes.
    assert served == [(100, 1, 7), (110, 7, 9), (180, 9, 14)]
    finish = {p.pid: p.finished_at for p in manager.processes()}
    assert finish == {1: 8, 3: 10, 2: 15}


def test_batch_io_schedule_releases_waiting_processes() -> None:
    sim = simulator()
    sim.processes.create("A", 3, syscalls=[Syscall(1, READ, track=150)])
    sim.processes.create("B", 3, syscalls=[Syscall(1, READ, track=10)])
    sim.processes.run(until=5)  # A em atendimento; B na fila
    assert len(sim.io.pending) == 1
    sim.io.schedule()  # atende B em lote, fora do relógio
    sim.processes.run(ticks=1)
    assert sim.processes.process(2).state is not ProcessState.BLOCKED
    sim.processes.run()
    assert not sim.processes.active()


def test_discarded_requests_do_not_leave_processes_blocked_forever() -> None:
    sim = simulator()
    sim.processes.create("A", 3, syscalls=[Syscall(1, READ, track=150)])
    sim.processes.create("B", 3, syscalls=[Syscall(1, READ, track=10)])
    sim.processes.run(until=5)
    assert sim.io.clear() == 1
    sim.processes.run()
    trace = "\\n".join(e.text for e in sim.processes.trace)
    assert "E/S #2 descartada, sem dados" in trace
    assert not sim.processes.active()


def test_processes_blocked_without_a_disk_driver_stall_the_simulation() -> None:
    sim = build_simulator()
    manager = ProcessManager(
        sim.clock, sim.events, ProcessConfig(), memory=sim.memory, io=sim.io
    )
    manager.create("A", 3, syscalls=[Syscall(1, READ, track=5)])
    with pytest.raises(SimulationStalled, match=r"P1 \(E/S #1\)"):
        manager.run()


# --- item 6: acesso à memória a cada tick ---------------------------------------------


def test_each_cpu_tick_accesses_the_next_page_through_the_memory_manager() -> None:
    sim = simulator(frames=2)
    sim.processes.create("A", 5, memory=12 * KIB, refs=refs("0 1 2 0"))
    sim.processes.run()
    trace = [e.text for e in sim.processes.trace if "acessa" in e.text]
    assert trace == [
        "P1 acessa a página 0 (leitura): page fault → moldura 4",
        "P1 acessa a página 1 (leitura): page fault → moldura 5",
        "P1 acessa a página 2 (leitura): page fault → moldura 4; "
        "vítima: PID 1, página 0",
        "P1 acessa a página 0 (leitura): page fault → moldura 5; "
        "vítima: PID 1, página 1",
        "P1 acessa a página 0 (leitura): acerto, moldura 5",  # o ciclo recomeça
    ]
    metrics = sim.processes.metrics().processes[0]
    assert (metrics.accesses, metrics.faults) == (5, 4)
    assert sim.memory.paging.totals.faults == 4


def test_dirty_pages_of_a_process_generate_swap_io() -> None:
    sim = simulator(frames=1)
    sim.processes.create("A", 2, memory=8 * KIB, refs=refs("0w 1"))
    sim.processes.run()
    origins = [request.origin for request in sim.io.pending]
    assert origins == ["memória: swap-out do processo 1, página 0, slot 0"]


def test_memory_is_released_when_the_process_finishes() -> None:
    sim = simulator()
    sim.processes.create("A", 2, memory=8 * KIB, refs=refs("0 1"))
    sim.processes.create("B", 2, kind=ProcessKind.CRITICAL, memory=2 * KIB)
    assert sim.memory.paging.pids() == (1,)
    assert [s.name for s in sim.memory.region.segments] == ["núcleo", "P2"]
    sim.processes.run()
    assert sim.memory.paging.pids() == ()
    assert [s.name for s in sim.memory.region.segments] == ["núcleo"]


def test_process_pids_skip_spaces_created_by_mem_create() -> None:
    sim = simulator()
    sim.memory.paging.create(1, 4 * KIB)
    sim.memory.reserve("P2", KIB)
    info = sim.processes.create("A", 2, memory=4 * KIB)
    assert info.pid == 3


def test_failed_memory_reservation_creates_no_process() -> None:
    sim = simulator()
    with pytest.raises(InsufficientContiguousMemory):
        sim.processes.create("grande", 2, kind=ProcessKind.CRITICAL, memory=13 * KIB)
    assert sim.processes.processes() == ()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"refs": refs("0")}, "exigem --memory"),
        ({"memory": 4 * KIB, "refs": refs("1")}, "página 1 fora do espaço"),
        ({"kind": ProcessKind.CRITICAL, "memory": KIB, "refs": refs("0")}, "críticos"),
        ({"syscalls": [Syscall(3, READ, track=1)]}, "entre 1 e 2"),
        ({"syscalls": [Syscall(0, READ, track=1)]}, "entre 1 e 2"),
        ({"syscalls": [Syscall(1, READ, track=1), Syscall(1, READ, track=2)]}, "duas"),
        ({"syscalls": [Syscall(1, READ, track=999)]}, "trilha 999"),
        ({"syscalls": [Syscall(1, READ)]}, "trilha ou um bloco"),
    ],
)
def test_invalid_profiles_are_rejected_before_allocating(
    kwargs: dict[str, object], message: str
) -> None:
    sim = simulator()
    with pytest.raises(InvalidArgument, match=message):
        sim.processes.create("x", 3, **kwargs)  # type: ignore[arg-type]
    assert sim.processes.processes() == ()
    assert sim.memory.paging.pids() == ()


def test_integrated_run_is_reproducible() -> None:
    def scenario() -> tuple[object, ...]:
        sim = simulator(frames=2, algorithm=SchedulingAlgorithm.SCAN)
        sim.processes.create(
            "A",
            6,
            memory=12 * KIB,
            refs=refs("0 1 2w"),
            syscalls=[Syscall(2, READ, track=150)],
        )
        sim.processes.create(
            "B", 4, priority=2, arrival=1, syscalls=[Syscall(1, WRITE, block=40)]
        )
        sim.processes.run()
        return sim.processes.trace, sim.processes.cpu_timeline, sim.processes.metrics()

    assert scenario() == scenario()


@pytest.mark.parametrize(
    ("algorithm", "distance", "direction"),
    [
        # 150 → 199 (borda) → 50: o SCAN inverte o sentido na borda
        (SchedulingAlgorithm.SCAN, 49 + 149, "DOWN"),
        # 150 → 199 → 0 (retorno) → 50: o C-SCAN mantém o sentido
        (SchedulingAlgorithm.CSCAN, 49 + 199 + 50, "UP"),
        (SchedulingAlgorithm.FCFS, 100, "UP"),
    ],
)
def test_serving_one_request_follows_the_algorithm_path(
    algorithm: SchedulingAlgorithm, distance: int, direction: str
) -> None:
    sim = simulator()
    sim.io.position_head(150)
    sim.io.submit(READ, track=50)
    served = sim.io.serve_next(algorithm)
    assert served is not None and served[1] == distance
    assert (sim.io.disk.head, sim.io.disk.direction.name) == (50, direction)
    assert sim.io.pending == ()


def test_batch_completion_is_not_mistaken_for_a_stall() -> None:
    """Regressão: depois de ``io_schedule``, a conclusão do lote ainda não foi
    entregue ao processo; a simulação não pode acusar travamento."""
    sim = simulator()
    sim.processes.create("A", 3, syscalls=[Syscall(1, READ, track=10)])
    sim.processes.run(ticks=1)  # A bloqueia; a requisição ainda está na fila
    assert len(sim.io.pending) == 1
    sim.io.schedule()
    assert sim.processes._driver.undelivered == (1,)  # type: ignore[union-attr]
    sim.processes.run()  # antes da correção: SimulationStalled
    assert sim.processes.process(1).state is ProcessState.DONE
