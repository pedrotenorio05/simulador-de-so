"""Ciclo de vida, prioridade + Round-Robin e métricas (§8.1, 8.4, 8.6, 8.7)."""

import pytest

from simulador_so.config import ProcessConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    InvalidArgument,
    InvalidTransition,
    UnknownProcess,
)
from simulador_so.domain.events import EventBus
from simulador_so.processes.models import (
    ALLOWED_TRANSITIONS,
    Process,
    ProcessKind,
    ProcessState,
)
from simulador_so.processes.service import ProcessManager

S = ProcessState


def manager(quantum: int = 3, preemption: bool = True) -> ProcessManager:
    clock = SimulationClock()
    config = ProcessConfig(quantum=quantum, preemption=preemption)
    return ProcessManager(clock, EventBus(clock), config)


def cpu_string(m: ProcessManager) -> str:
    return "".join("-" if pid is None else str(pid) for _, pid in m.cpu_timeline)


def states(m: ProcessManager, pid: int) -> list[tuple[str, int, int]]:
    return [(i.state.value, i.start, i.end) for i in m.process(pid).intervals]


# --- item 1: transições -----------------------------------------------------------


def test_process_walks_valid_transitions_until_done() -> None:
    m = manager()
    m.create("A", 2, arrival=1)
    m.run()
    assert states(m, 1) == [("NOVO", 0, 1), ("EXECUTANDO", 1, 3)]
    info = m.process(1)
    assert (info.state, info.finished_at, info.first_run) == (S.DONE, 3, 1)


@pytest.mark.parametrize("source", list(ProcessState))
def test_every_disallowed_transition_is_rejected(source: ProcessState) -> None:
    for target in ProcessState:
        process = Process(1, "x", 3, ProcessKind.NORMAL, 0, 5, 0, state=source)
        if target in ALLOWED_TRANSITIONS[source]:
            process.move(target, 0)
            assert process.state is target
        else:
            with pytest.raises(
                InvalidTransition, match=f"{source.value} → {target.value}"
            ):
                process.move(target, 0)
            assert process.state is source


def test_transition_table_matches_the_lifecycle() -> None:
    assert {
        S.NEW: {S.READY},
        S.READY: {S.RUNNING},
        S.RUNNING: {S.READY, S.BLOCKED, S.DONE},
        S.BLOCKED: {S.READY},
        S.DONE: set(),
    } == ALLOWED_TRANSITIONS


def test_transitions_cannot_go_back_in_time() -> None:
    process = Process(1, "x", 3, ProcessKind.NORMAL, 0, 5, created_at=5)
    with pytest.raises(InvalidTransition, match="passado"):
        process.move(S.READY, 4)


# --- item 4: Round-Robin ----------------------------------------------------


def test_round_robin_respects_quantum_and_fifo_order() -> None:
    m = manager(quantum=2)
    for name in "ABC":
        m.create(name, 4)  # mesma prioridade, mesma chegada: ordem do PID
    m.run()
    assert cpu_string(m) == "112233112233"
    assert m.metrics().quantum_expirations == 3  # a 2ª rodada termina os bursts


def test_expired_process_goes_behind_a_new_arrival() -> None:
    m = manager(quantum=2)
    m.create("A", 4)
    m.create("B", 2, arrival=1)  # chega enquanto A executa
    m.run()
    assert cpu_string(m) == "112211"


def test_single_process_keeps_running_without_context_switches() -> None:
    m = manager(quantum=1)
    m.create("A", 4)
    m.run()
    metrics = m.metrics()
    assert (metrics.dispatches, metrics.context_switches) == (4, 0)


# --- item 5: prioridade -----------------------------------------------------------


def test_highest_priority_queue_is_selected_first() -> None:
    m = manager(quantum=10)
    m.create("baixa", 2, priority=5)
    m.create("media", 2, priority=3)
    m.create("alta", 2, priority=1)
    m.run()
    assert cpu_string(m) == "332211"


def test_preemption_by_higher_priority_arrival() -> None:
    m = manager(quantum=10, preemption=True)
    m.create("A", 4, priority=3)
    m.create("urgente", 2, priority=1, arrival=1)
    m.run()
    assert cpu_string(m) == "122111"
    assert m.metrics().preemptions == 1
    assert states(m, 1) == [
        ("EXECUTANDO", 0, 1),
        ("PRONTO", 1, 3),
        ("EXECUTANDO", 3, 6),
    ]


def test_without_preemption_the_running_process_finishes_its_quantum() -> None:
    m = manager(quantum=10, preemption=False)
    m.create("A", 4, priority=3)
    m.create("urgente", 2, priority=1, arrival=1)
    m.run()
    assert cpu_string(m) == "111122"
    assert m.metrics().preemptions == 0


def test_equal_priority_arrival_does_not_preempt() -> None:
    m = manager(quantum=10)
    m.create("A", 3, priority=2)
    m.create("B", 1, priority=2, arrival=1)
    m.run()
    assert cpu_string(m) == "1112"


# --- item 8: métricas calculadas à mão --------------------------------------------


def test_metrics_of_a_small_hand_computed_scenario() -> None:
    """quantum 3; A(5) chega em 0, B(3) em 1, C(2, prioridade 1) em 4.

    Linha do tempo: A A A B C C A A B B
      A: espera 3..6 (3 ms); TAT 8; resposta 0
      B: espera 1..3 e 4..8 (6 ms); TAT 9; resposta 2
      C: espera 0; TAT 2; resposta 0
    """
    m = manager(quantum=3)
    m.create("A", 5)
    m.create("B", 3, arrival=1)
    m.create("C", 2, priority=1, arrival=4)
    m.run()
    assert cpu_string(m) == "1112331122"
    metrics = m.metrics()
    table = {
        p.pid: (p.turnaround, p.waiting, p.response, p.cpu_time)
        for p in metrics.processes
    }
    assert table == {1: (8, 3, 0, 5), 2: (9, 6, 2, 3), 3: (2, 0, 0, 2)}
    assert metrics.average("turnaround") == pytest.approx(19 / 3)
    assert (metrics.busy, metrics.window, metrics.utilization) == (10, 10, 1.0)
    # despachos: A, B, C, A, B; trocas: A→B, B→C, C→A, A→B
    assert (metrics.dispatches, metrics.context_switches) == (5, 4)


def test_idle_time_lowers_utilization_and_is_not_a_context_switch() -> None:
    m = manager()
    m.create("A", 2)
    m.create("B", 2, arrival=6)
    m.run()
    assert cpu_string(m) == "11----22"
    metrics = m.metrics()
    assert (metrics.busy, metrics.window, metrics.idle) == (4, 8, 4)
    assert metrics.utilization == pytest.approx(0.5)
    assert metrics.context_switches == 1  # A → (ociosa) → B


def test_same_process_after_idle_is_not_a_context_switch() -> None:
    m = manager(quantum=1)
    m.create("A", 1)
    m.run()
    m.create("A2", 1, arrival=2)  # PID 2
    m.run()
    assert m.metrics().context_switches == 1
    m2 = manager(quantum=1)
    m2.create("A", 3)
    m2.run(ticks=1)
    assert m2.metrics().context_switches == 0


def test_waiting_time_sums_only_ready_intervals() -> None:
    m = manager(quantum=1)
    m.create("A", 2)
    m.create("B", 2)
    m.run()
    for p in m.metrics().processes:
        info = m.process(p.pid)
        total = sum(i.duration for i in info.intervals)
        assert p.waiting + p.cpu_time + p.blocked == total - (info.arrival - 0)


def test_trace_and_events_are_reproducible() -> None:
    def scenario() -> tuple[object, ...]:
        m = manager(quantum=2)
        m.create("A", 5, priority=2)
        m.create("B", 3, priority=1, arrival=2)
        m.create("C", 4, priority=2, arrival=1)
        m.run()
        return (m.trace, m.cpu_timeline, m.metrics())

    assert scenario() == scenario()


# --- execução e validação ---------------------------------------------------------


def test_run_limits_and_partial_metrics() -> None:
    m = manager()
    m.create("A", 10)
    m.run(ticks=4)
    assert m.now == 4 and m.process(1).cpu_used == 4
    m.run(until=6)
    assert m.now == 6
    partial = m.metrics().processes[0]
    assert (partial.turnaround, partial.cpu_time) == (None, 6)
    with pytest.raises(InvalidArgument, match="já passou"):
        m.run(until=2)


def test_arrival_is_relative_to_creation_time() -> None:
    m = manager()
    m.create("A", 2)
    m.run()
    late = m.create("B", 1, arrival=3)
    assert late.arrival == m.now + 3


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"name": "", "burst": 1}, "nome"),
        ({"name": "x", "burst": 0}, "burst"),
        ({"name": "x", "burst": 1, "priority": 0}, "prioridade"),
        ({"name": "x", "burst": 1, "priority": 6}, "faixa"),
        ({"name": "x", "burst": 1, "arrival": -1}, "chegada"),
    ],
)
def test_invalid_processes_are_rejected(
    kwargs: dict[str, object], message: str
) -> None:
    m = manager()
    name = kwargs.pop("name")
    burst = kwargs.pop("burst")
    with pytest.raises(InvalidArgument, match=message):
        m.create(name, burst, **kwargs)  # type: ignore[arg-type]
    assert m.processes() == ()


def test_unknown_pid_and_quantum_validation() -> None:
    m = manager()
    with pytest.raises(UnknownProcess):
        m.process(42)
    with pytest.raises(InvalidArgument):
        m.configure(quantum=0)
    m.configure(quantum=7, preemption=False)
    assert (m.quantum, m.preemption) == (7, False)
