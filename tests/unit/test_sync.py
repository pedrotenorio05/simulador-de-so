"""Mutex e carga aleatória (§8.5; §8.7, itens 7 e 9)."""

import random

import pytest

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import ProcessConfig, SimulatorConfig
from simulador_so.domain.errors import InvalidArgument, ProcessError, SimulationStalled
from simulador_so.domain.units import KIB
from simulador_so.io.models import Operation
from simulador_so.processes.models import ProcessState, SyncOp, Syscall
from simulador_so.processes.sync import MutexTable
from simulador_so.processes.workload import random_workload


def simulator(quantum: int = 2, seed: int = 42) -> Simulator:
    return build_simulator(
        SimulatorConfig(seed=seed, process=ProcessConfig(quantum=quantum))
    )


def section(lock: int, unlock: int, name: str = "m") -> list[SyncOp]:
    return [SyncOp(lock, True, name), SyncOp(unlock, False, name)]


# --- tabela de mutexes ---------------------------------------------------------


def test_owner_and_fifo_handoff() -> None:
    table = MutexTable()
    assert table.lock("m", 1) is True
    assert table.lock("m", 2) is False
    assert table.lock("m", 3) is False
    assert table.unlock("m", 1) == 2  # o primeiro da fila recebe a posse
    assert table.owner("m") == 2
    assert table.unlock("m", 2) == 3
    assert table.unlock("m", 3) is None
    assert table.owner("m") is None
    [info] = table.info()
    assert (info.acquisitions, info.contentions) == (3, 2)
    table.check()


def test_only_the_owner_unlocks_and_locks_are_not_recursive() -> None:
    table = MutexTable()
    with pytest.raises(ProcessError, match="dono: ninguém"):
        table.unlock("m", 1)
    table.lock("m", 1)
    with pytest.raises(ProcessError, match="dono: P1"):
        table.unlock("m", 2)
    with pytest.raises(ProcessError, match="não é recursivo"):
        table.lock("m", 1)


# --- item 7: exclusão mútua ------------------------------------------------------


def test_two_processes_never_share_the_critical_section() -> None:
    sim = simulator(quantum=1)
    sim.processes.create("A", 6, sync=section(1, 5))
    sim.processes.create("B", 6, sync=section(1, 5))
    sim.processes.run()
    trace = [e.text for e in sim.processes.trace if "mutex" in e.text]
    assert trace == [
        "P1 (A) adquire o mutex m",
        "P2 (B) tenta o mutex m, ocupado por P1: BLOQUEADO na fila do mutex",
        "P1 (A) libera o mutex m; a posse passa a P2, o primeiro da fila",
        "P2 (B) desbloqueia (recebeu o mutex m)",
        "P2 (B) libera o mutex m",
    ]
    blocked = [
        i for i in sim.processes.process(2).intervals if i.state is ProcessState.BLOCKED
    ]
    assert len(blocked) == 1


def test_waiters_are_served_in_fifo_order() -> None:
    sim = simulator(quantum=1)
    sim.processes.create("dono", 8, sync=section(1, 7))
    for name in ("primeiro", "segundo", "terceiro"):
        sim.processes.create(name, 3, sync=section(1, 2))
    sim.processes.run(until=6)
    assert sim.processes.mutexes.info()[0].waiters == (2, 3, 4)
    sim.processes.run()
    heirs = [e.text for e in sim.processes.trace if "recebeu o mutex" in e.text]
    assert [text.split()[0] for text in heirs] == ["P2", "P3", "P4"]


@pytest.mark.parametrize("seed", range(25))
def test_mutual_exclusion_holds_under_random_interleavings(seed: int) -> None:
    rng = random.Random(seed)
    sim = simulator(quantum=rng.randint(1, 3))
    manager = sim.processes
    sections: dict[int, tuple[int, int]] = {}
    for index in range(rng.randint(2, 5)):
        burst = rng.randint(4, 9)
        lock = rng.randint(1, burst - 2)
        unlock = rng.randint(lock + 1, burst - 1)
        info = manager.create(
            f"p{index}",
            burst,
            priority=rng.randint(1, 3),
            arrival=rng.randint(0, 4),
            sync=section(lock, unlock),
        )
        sections[info.pid] = (lock, unlock)
    while manager.active():
        owner_before = manager.mutexes.owner("m")
        manager.step()
        manager.mutexes.check()
        _, pid = manager.cpu_timeline[-1]
        if pid is None:
            continue
        executed = manager.process(pid).cpu_used - 1  # índice do ms recém-executado
        lock, unlock = sections[pid]
        if lock <= executed < unlock:
            assert owner_before == pid, (seed, pid, executed)
        assert manager.now < 500
    holders = {
        e.pid for e in manager.trace if "adquire" in e.text or "recebeu" in e.text
    }
    assert holders == set(sections)  # todos entraram na seção crítica uma vez


def test_deadlock_is_detected_and_explained() -> None:
    sim = simulator(quantum=1)
    sim.processes.create(
        "A",
        6,
        sync=[
            SyncOp(1, True, "x"),
            SyncOp(3, True, "y"),
            SyncOp(4, False, "y"),
            SyncOp(5, False, "x"),
        ],
    )
    sim.processes.create(
        "B",
        6,
        sync=[
            SyncOp(1, True, "y"),
            SyncOp(3, True, "x"),
            SyncOp(4, False, "x"),
            SyncOp(5, False, "y"),
        ],
    )
    with pytest.raises(SimulationStalled) as error:
        sim.processes.run()
    message = error.value.message
    assert "deadlock?" in message
    assert "P1 espera o mutex y, com P2" in message
    assert "P2 espera o mutex x, com P1" in message


def test_mutex_and_io_can_be_combined() -> None:
    sim = simulator(quantum=5)
    sim.processes.create(
        "A", 5, sync=section(1, 3), syscalls=[Syscall(2, Operation.WRITE, track=40)]
    )  # grava segurando o mutex
    sim.processes.create("B", 3, sync=section(1, 2))
    sim.processes.run()
    a = sim.processes.process(1)
    reasons = [
        e.text for e in sim.processes.trace if e.pid == 2 and "BLOQUEADO" in e.text
    ]
    assert len(reasons) == 1 and "ocupado por P1" in reasons[0]
    assert a.state is ProcessState.DONE


@pytest.mark.parametrize(
    ("ops", "message"),
    [
        ([SyncOp(1, False, "m")], "não tem esse mutex"),
        ([SyncOp(1, True, "m")], "não liberado"),
        ([SyncOp(1, True, "m"), SyncOp(2, True, "m")], "já está com o processo"),
        (section(0, 2), "entre 1 e 4"),
        (section(1, 5), "entre 1 e 4"),
        ([SyncOp(1, True, "m"), SyncOp(1, False, "m")], "dois eventos"),
        (section(1, 2, name="com espaço"), "nome de mutex inválido"),
    ],
)
def test_invalid_sync_profiles_are_rejected(ops: list[SyncOp], message: str) -> None:
    sim = simulator()
    with pytest.raises(InvalidArgument, match=message):
        sim.processes.create("x", 5, sync=ops)
    assert sim.processes.processes() == ()


def test_sync_point_cannot_coincide_with_a_syscall() -> None:
    sim = simulator()
    with pytest.raises(InvalidArgument, match="dois eventos"):
        sim.processes.create(
            "x", 5, sync=section(2, 3), syscalls=[Syscall(2, Operation.READ, track=1)]
        )


# --- item 9: carga aleatória reproduzível -----------------------------------------


def run_random(seed: int) -> tuple[object, ...]:
    sim = simulator(seed=seed)
    specs = random_workload(sim.rng, 6, page_size=4 * KIB, tracks=200)
    for spec in specs:
        sim.processes.create(
            spec.name,
            spec.burst,
            priority=spec.priority,
            arrival=spec.arrival,
            memory=spec.memory,
            refs=spec.refs,
            syscalls=spec.syscalls,
        )
    sim.processes.run()
    return (
        specs,
        sim.processes.trace,
        sim.processes.cpu_timeline,
        sim.processes.metrics(),
    )


def test_same_seed_gives_the_same_timeline() -> None:
    assert run_random(7) == run_random(7)


def test_different_seeds_give_different_workloads() -> None:
    assert run_random(7)[0] != run_random(8)[0]


def test_random_workloads_always_finish() -> None:
    for seed in range(20):
        _, _, _, metrics = run_random(seed)
        assert all(p.finished_at is not None for p in metrics.processes)  # type: ignore[attr-defined]


def test_workload_size_is_bounded() -> None:
    with pytest.raises(ValueError):
        random_workload(random.Random(1), 0, page_size=4096, tracks=200)
    with pytest.raises(ValueError):
        random_workload(random.Random(1), 51, page_size=4096, tracks=200)
