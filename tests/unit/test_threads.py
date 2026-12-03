"""Threads: várias tarefas escalonáveis por processo, no modelo do Linux."""

import random

import pytest

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import ProcessConfig, SimulatorConfig
from simulador_so.domain.errors import InvalidArgument, SimulatorError
from simulador_so.domain.units import KIB
from simulador_so.io.models import Operation
from simulador_so.processes.models import (
    PageReference,
    ProcessKind,
    ProcessState,
    SyncOp,
    Syscall,
)

PAGE = 4 * KIB


def simulator(quantum: int = 2) -> Simulator:
    return build_simulator(SimulatorConfig(process=ProcessConfig(quantum=quantum)))


def refs(text: str) -> tuple[PageReference, ...]:
    return tuple(
        PageReference(int(t.rstrip("w")), t.endswith("w")) for t in text.split()
    )


def test_tids_share_the_pid_numbering_and_main_thread_is_the_process() -> None:
    sim = simulator()
    main = sim.processes.create("srv", 3)
    t2 = sim.processes.create_thread(1, "worker", 2)
    other = sim.processes.create("editor", 2)
    assert (main.pid, main.tgid, main.is_main_thread) == (1, 1, True)
    assert (t2.pid, t2.tgid, t2.is_main_thread) == (2, 1, False)
    assert other.pid == 3  # o próximo PID pula o TID já usado
    assert sim.processes.process(1).threads == (1, 2)


def test_threads_inherit_priority_kind_and_arrival() -> None:
    sim = simulator()
    sim.processes.create("srv", 3, priority=1, arrival=5)
    thread = sim.processes.create_thread(1, "worker", 2)
    assert (thread.priority, thread.kind, thread.arrival) == (1, ProcessKind.NORMAL, 5)
    sim.processes.run()
    late = sim.processes.create("tarde", 4)
    sim.processes.run(ticks=1)
    spawned = sim.processes.create_thread(late.pid, "filha", 1)
    assert spawned.arrival == sim.processes.now  # processo já chegou: pronta agora


def test_threads_of_a_process_share_its_address_space() -> None:
    sim = simulator()
    sim.processes.create("srv", 2, memory=8 * KIB, refs=refs("0 1"))
    sim.processes.create_thread(1, "worker", 2, refs=refs("1 0w"))
    sim.processes.run()
    trace = [e.text for e in sim.processes.trace if "acessa" in e.text]
    assert trace == [
        "P1 acessa a página 0 (leitura): page fault → moldura 4",
        "P1 acessa a página 1 (leitura): page fault → moldura 5",
        "T2 de P1 acessa a página 1 (leitura): acerto, moldura 5",
        "T2 de P1 acessa a página 0 (escrita): acerto, moldura 4",
    ]
    assert sim.memory.paging.pids() == ()  # liberado no fim da última thread


def test_memory_is_released_only_after_the_last_thread() -> None:
    sim = simulator(quantum=10)
    sim.processes.create("srv", 1, memory=4 * KIB, refs=refs("0"))
    sim.processes.create_thread(1, "longa", 4)
    sim.processes.run(until=2)
    assert sim.processes.process(1).state is ProcessState.DONE
    assert sim.memory.paging.pids() == (1,)  # a thread 2 ainda usa a memória
    sim.processes.run()
    assert sim.memory.paging.pids() == ()


def test_critical_process_threads_share_the_segment() -> None:
    sim = simulator()
    sim.processes.create("rt", 2, kind=ProcessKind.CRITICAL, memory=2 * KIB)
    sim.processes.create_thread(1, "rt-aux", 3)
    sim.processes.run(until=3)
    assert [s.name for s in sim.memory.region.segments] == ["núcleo", "P1"]
    sim.processes.run()
    assert [s.name for s in sim.memory.region.segments] == ["núcleo"]
    other = sim.processes.create("rt2", 2, kind=ProcessKind.CRITICAL, memory=KIB)
    with pytest.raises(InvalidArgument, match="críticos"):
        sim.processes.create_thread(other.pid, "x", 2, refs=refs("0"))


def test_context_switches_between_threads_are_counted_apart() -> None:
    sim = simulator(quantum=1)
    sim.processes.create("A", 2)
    sim.processes.create_thread(1, "A2", 2)
    sim.processes.create("B", 1)
    sim.processes.run()
    cpu = "".join(str(pid) for _, pid in sim.processes.cpu_timeline)
    assert cpu == "12312"
    metrics = sim.processes.metrics()
    # 1→2 (mesmo processo), 2→3, 3→1, 1→2 (mesmo processo)
    assert (metrics.context_switches, metrics.thread_switches) == (4, 2)


def test_threads_contend_for_mutexes() -> None:
    sim = simulator(quantum=1)
    section = [SyncOp(1, True, "m"), SyncOp(3, False, "m")]
    sim.processes.create("A", 4, sync=section)
    sim.processes.create_thread(1, "A2", 4, sync=section)
    sim.processes.run()
    trace = [e.text for e in sim.processes.trace if "mutex" in e.text]
    assert trace[1] == (
        "T2 de P1 (A2) tenta o mutex m, ocupado por P1: BLOQUEADO na fila do mutex"
    )
    assert "a posse passa a T2 de P1, o primeiro da fila" in trace[2]


def test_group_metrics_sum_the_threads() -> None:
    sim = simulator(quantum=1)
    sim.processes.create("A", 2)
    sim.processes.create_thread(1, "A2", 3)
    sim.processes.run()
    metrics = sim.processes.metrics()
    [group] = metrics.groups
    per_thread = {m.pid: m for m in metrics.processes}
    assert (group.pid, group.threads, group.cpu_time) == (1, 2, 5)
    assert group.finished_at == max(m.finished_at or 0 for m in per_thread.values())
    assert group.turnaround == group.finished_at
    assert group.waiting == per_thread[1].waiting + per_thread[2].waiting
    assert group.response == 0


def test_thread_syscall_blocks_only_that_thread() -> None:
    sim = simulator(quantum=5)
    sim.processes.create("A", 3)
    sim.processes.create_thread(
        1, "io", 2, syscalls=[Syscall(1, Operation.READ, track=80)]
    )
    sim.processes.run(until=5)
    assert sim.processes.process(2).state is ProcessState.BLOCKED
    assert sim.processes.process(1).state is ProcessState.DONE
    sim.processes.run()
    assert not sim.processes.active()


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        (lambda m: m.create_thread(9, "x", 1), "inexistente"),
        (
            lambda m: (
                m.create("A", 2),
                m.create_thread(1, "b", 1),
                m.create_thread(2, "c", 1),
            ),
            "informe o PID do processo",
        ),
        (
            lambda m: (m.create("A", 1), m.run(), m.create_thread(1, "x", 1)),
            "já terminou",
        ),
        (lambda m: (m.create("A", 2), m.create_thread(1, "x", 0)), "burst"),
        (lambda m: (m.create("A", 2), m.create_thread(1, "", 1)), "nome"),
        (
            lambda m: (m.create("A", 2), m.create_thread(1, "x", 2, refs=refs("0"))),
            "exigem --memory",
        ),
    ],
)
def test_invalid_threads_are_rejected(setup: object, message: str) -> None:
    sim = simulator()
    with pytest.raises(SimulatorError, match=message):
        setup(sim.processes)  # type: ignore[operator]
    sim.processes.check()


@pytest.mark.parametrize("seed", range(20))
def test_invariants_hold_with_random_threads(seed: int) -> None:
    rng = random.Random(seed)
    sim = simulator(quantum=rng.randint(1, 3))
    manager = sim.processes
    for index in range(rng.randint(1, 3)):
        pages = rng.randint(1, 3)
        info = manager.create(
            f"p{index}",
            rng.randint(2, 5),
            priority=rng.randint(1, 3),
            arrival=rng.randint(0, 3),
            memory=pages * PAGE,
            refs=tuple(PageReference(rng.randrange(pages)) for _ in range(2)),
        )
        for t in range(rng.randint(0, 3)):
            burst = rng.randint(3, 6)
            lock = rng.randint(1, burst - 2)
            manager.create_thread(
                info.pid,
                f"t{t}",
                burst,
                refs=(PageReference(rng.randrange(pages), rng.random() < 0.5),),
                sync=[SyncOp(lock, True, "m"), SyncOp(lock + 1, False, "m")],
            )
    while manager.active():
        manager.step()
        manager.check()
        sim.memory.paging.check()
        assert manager.now < 500
    assert sim.memory.paging.pids() == ()
