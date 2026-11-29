"""Gerenciador de processos: criação, escalonamento e métricas.

O tempo é discreto: um tick é 1 ms lógico do :class:`SimulationClock`
compartilhado, que só avança aqui. Cada tick ``[t, t+1)`` segue sempre a
mesma ordem, o que torna a linha do tempo reproduzível:

1. processos com chegada ``≤ t`` passam de NOVO a PRONTO, em ordem de PID;
2. **preempção por prioridade** (se ligada): havendo um pronto de prioridade
   estritamente mais alta que o que executa, o atual volta ao **fim** da sua
   fila, com o quantum zerado;
3. com a CPU livre, é despachada a cabeça da fila não vazia de maior
   prioridade (prioridade **menor** é mais alta: 1 vem antes de 2);
4. o processo em execução consome 1 ms de CPU; sem processo, a CPU fica
   ociosa;
5. em ``t+1``: o processo termina se o burst acabou; senão, se usou o quantum
   inteiro, volta ao fim da fila da sua prioridade (Round-Robin).

Convenções:

- **troca de contexto**: cada despacho de um processo diferente do último que
  executou. O primeiro despacho não conta, e a CPU ociosa não é uma entidade:
  "P1 → ociosa → P1" não é troca; "P1 → ociosa → P2" é uma troca;
- **janela observada** (para a utilização): da primeira chegada até a última
  conclusão (ou até agora, se ainda há processos ativos);
- empates (mesma chegada, mesma prioridade) são resolvidos pelo PID.

Não há envelhecimento (*aging*): um processo de prioridade baixa pode esperar
indefinidamente enquanto houver processos mais prioritários (*starvation*).
"""

from collections import deque
from dataclasses import dataclass

from simulador_so.config import (
    MAX_PRIORITY_LEVEL,
    MAX_QUANTUM,
    MIN_PRIORITY_LEVEL,
    ProcessConfig,
)
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import InvalidArgument, UnknownProcess
from simulador_so.domain.events import EventBus
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)
from simulador_so.processes.models import (
    Process,
    ProcessKind,
    ProcessState,
    StateInterval,
)

EVENT_SOURCE = "process"
MAX_BURST = 100_000
MAX_ARRIVAL = 1_000_000
MAX_RUN_TICKS = 1_000_000
MAX_NAME_LENGTH = 32


@dataclass(frozen=True, slots=True)
class TraceEvent:
    time: int
    pid: int | None
    text: str


@dataclass(frozen=True, slots=True)
class ProcessInfo:
    pid: int
    name: str
    priority: int
    kind: ProcessKind
    state: ProcessState
    arrival: int
    burst: int
    cpu_used: int
    first_run: int | None
    finished_at: int | None
    block_reason: str | None
    intervals: tuple[StateInterval, ...]

    @property
    def remaining(self) -> int:
        return self.burst - self.cpu_used


@dataclass(frozen=True, slots=True)
class ProcessMetrics:
    pid: int
    name: str
    arrival: int
    finished_at: int | None
    turnaround: int | None
    waiting: int
    response: int | None
    cpu_time: int
    blocked: int


@dataclass(frozen=True, slots=True)
class SystemMetrics:
    processes: tuple[ProcessMetrics, ...]
    window_start: int | None
    window_end: int | None
    busy: int
    context_switches: int
    dispatches: int
    preemptions: int
    quantum_expirations: int

    @property
    def window(self) -> int:
        if self.window_start is None or self.window_end is None:
            return 0
        return self.window_end - self.window_start

    @property
    def idle(self) -> int:
        return self.window - self.busy

    @property
    def utilization(self) -> float:
        """Fração da janela observada em que a CPU executou algum processo."""
        return self.busy / self.window if self.window else 0.0

    def average(self, attribute: str) -> float | None:
        values = [
            getattr(m, attribute)
            for m in self.processes
            if m.finished_at is not None and getattr(m, attribute) is not None
        ]
        return sum(values) / len(values) if values else None


class ProcessManager:
    def __init__(
        self, clock: SimulationClock, events: EventBus, config: ProcessConfig
    ) -> None:
        self._clock = clock
        self._events = events
        self._quantum = config.quantum
        self._preemption = config.preemption
        self._processes: dict[int, Process] = {}
        self._ready: dict[int, deque[int]] = {
            level: deque()
            for level in range(MIN_PRIORITY_LEVEL, MAX_PRIORITY_LEVEL + 1)
        }
        self._running: int | None = None
        self._last_dispatched: int | None = None
        self._next_pid = 1
        self._trace: list[TraceEvent] = []
        self._cpu: list[tuple[int, int | None]] = []
        self._idle_since: int | None = None
        self._idle_mark = 0  # posição no registro onde a ociosidade começou
        self._context_switches = 0
        self._dispatches = 0
        self._preemptions = 0
        self._quantum_expirations = 0

    # --- consultas ----------------------------------------------------------------

    @property
    def now(self) -> int:
        return self._clock.now

    @property
    def quantum(self) -> int:
        return self._quantum

    @property
    def preemption(self) -> bool:
        return self._preemption

    @property
    def running(self) -> int | None:
        return self._running

    @property
    def trace(self) -> tuple[TraceEvent, ...]:
        return tuple(self._trace)

    @property
    def cpu_timeline(self) -> tuple[tuple[int, int | None], ...]:
        """(instante, PID em execução ou ``None`` para CPU ociosa), por tick."""
        return tuple(self._cpu)

    def ready_queues(self) -> dict[int, tuple[int, ...]]:
        return {level: tuple(queue) for level, queue in self._ready.items()}

    def process(self, pid: int) -> ProcessInfo:
        return self._info(self._get(pid))

    def processes(self) -> tuple[ProcessInfo, ...]:
        return tuple(self._info(p) for p in self._processes.values())

    def active(self) -> bool:
        return any(p.state is not ProcessState.DONE for p in self._processes.values())

    def metrics(self) -> SystemMetrics:
        now = self.now
        per_process = []
        for p in self._processes.values():
            per_process.append(
                ProcessMetrics(
                    p.pid,
                    p.name,
                    p.arrival,
                    p.finished_at,
                    None if p.finished_at is None else p.finished_at - p.arrival,
                    p.time_in(ProcessState.READY, now),
                    None if p.first_run is None else p.first_run - p.arrival,
                    p.time_in(ProcessState.RUNNING, now),
                    p.time_in(ProcessState.BLOCKED, now),
                )
            )
        start = min((p.arrival for p in self._processes.values()), default=None)
        if start is None:
            end = None
        elif self.active():
            end = max(now, start)
        else:
            end = max(p.finished_at or 0 for p in self._processes.values())
        busy = sum(
            1
            for time, pid in self._cpu
            if pid is not None
            and start is not None
            and end is not None
            and start <= time < end
        )
        return SystemMetrics(
            tuple(per_process),
            start,
            end,
            busy,
            self._context_switches,
            self._dispatches,
            self._preemptions,
            self._quantum_expirations,
        )

    # --- alterações ---------------------------------------------------------------

    def configure(
        self, *, quantum: int | None = None, preemption: bool | None = None
    ) -> None:
        if quantum is not None:
            require_positive_int(quantum, "quantum")
            if quantum > MAX_QUANTUM:
                raise InvalidArgument(f"quantum acima de {MAX_QUANTUM} ms")
            self._quantum = quantum
        if preemption is not None:
            self._preemption = preemption

    def create(
        self,
        name: str,
        burst: int,
        *,
        priority: int = 3,
        kind: ProcessKind = ProcessKind.NORMAL,
        arrival: int = 0,
    ) -> ProcessInfo:
        """Cria um processo que chega ``arrival`` ms depois de agora."""
        if not name or len(name) > MAX_NAME_LENGTH or not name.isprintable():
            raise InvalidArgument(
                f"nome de processo inválido: {name!r} (1 a {MAX_NAME_LENGTH} "
                "caracteres visíveis)"
            )
        require_positive_int(burst, "burst")
        if burst > MAX_BURST:
            raise InvalidArgument(f"burst acima de {MAX_BURST} ms")
        require_positive_int(priority, "prioridade")
        if not MIN_PRIORITY_LEVEL <= priority <= MAX_PRIORITY_LEVEL:
            raise InvalidArgument(
                f"prioridade fora da faixa {MIN_PRIORITY_LEVEL} (mais alta) a "
                f"{MAX_PRIORITY_LEVEL} (mais baixa)"
            )
        require_non_negative_int(arrival, "chegada")
        if arrival > MAX_ARRIVAL:
            raise InvalidArgument(f"chegada acima de {MAX_ARRIVAL} ms")
        process = Process(
            pid=self._next_pid,
            name=name,
            priority=priority,
            kind=kind,
            arrival=self.now + arrival,
            burst=burst,
            created_at=self.now,
        )
        self._next_pid += 1
        self._processes[process.pid] = process
        self._publish(
            "created",
            pid=process.pid,
            name=name,
            priority=priority,
            arrival=process.arrival,
            burst=burst,
        )
        return self._info(process)

    def step(self) -> tuple[TraceEvent, ...]:
        """Executa um tick e devolve os eventos que ele produziu."""
        mark = len(self._trace)
        self._tick()
        return tuple(self._trace[mark:])

    def run(
        self, *, ticks: int | None = None, until: int | None = None
    ) -> tuple[TraceEvent, ...]:
        """Avança a simulação.

        Sem limites, roda até todos os processos concluírem. ``ticks`` limita
        a quantidade de ticks; ``until``, o instante final.
        """
        if ticks is not None:
            require_positive_int(ticks, "número de ticks")
        if until is not None:
            require_non_negative_int(until, "instante final")
            if until < self.now:
                raise InvalidArgument(
                    f"o instante {until} ms já passou (agora: {self.now} ms)"
                )
        mark = len(self._trace)
        executed = 0
        while True:
            if ticks is not None and executed >= ticks:
                break
            if until is not None and self.now >= until:
                break
            if ticks is None and until is None and not self.active():
                break
            if executed >= MAX_RUN_TICKS:
                raise InvalidArgument(
                    f"limite de {MAX_RUN_TICKS} ticks por execução atingido"
                )
            self._tick()
            executed += 1
        self._close_idle()
        return tuple(self._trace[mark:])

    # --- o tick -------------------------------------------------------------------

    def _tick(self) -> None:
        t = self.now
        self._before_tick(t)
        self._admit_arrivals(t)
        self._maybe_preempt(t)
        if self._running is None:
            self._dispatch(t)
        running = self._running
        if running is None:
            if self._idle_since is None and self.active():
                self._idle_since = t
                self._idle_mark = len(self._trace)
            self._cpu.append((t, None))
        else:
            self._close_idle()
            process = self._processes[running]
            process.cpu_used += 1
            process.quantum_used += 1
            self._cpu.append((t, running))
            self._on_cpu_tick(process, t)
        self._clock.advance(1)
        if running is not None and self._running == running:
            self._after_tick(self._processes[running], t + 1)

    def _before_tick(self, t: int) -> None:
        """Gancho para eventos externos no início do tick (ex.: fim de E/S)."""

    def _on_cpu_tick(self, process: Process, t: int) -> None:
        """Gancho chamado a cada ms de CPU consumido (ex.: acesso à memória)."""

    def _after_cpu_tick(self, process: Process, now: int) -> bool:
        """Gancho no fim do tick; devolve ``True`` se o processo bloqueou."""
        return False

    def _admit_arrivals(self, t: int) -> None:
        for process in sorted(self._processes.values(), key=lambda p: p.pid):
            if process.state is ProcessState.NEW and process.arrival <= t:
                process.move(ProcessState.READY, t)
                self._ready[process.priority].append(process.pid)
                self._log(
                    t,
                    process.pid,
                    f"{_label(process)} chega (prioridade {process.priority})",
                )
                self._publish("arrived", pid=process.pid)

    def _highest_ready(self) -> int | None:
        for level in sorted(self._ready):
            if self._ready[level]:
                return level
        return None

    def _maybe_preempt(self, t: int) -> None:
        if not self._preemption or self._running is None:
            return
        current = self._processes[self._running]
        level = self._highest_ready()
        if level is not None and level < current.priority:
            challenger = self._processes[self._ready[level][0]]
            self._preemptions += 1
            self._requeue(current, t)
            self._log(
                t,
                current.pid,
                f"{_label(current)} é preemptado por {_label(challenger)} "
                f"(prioridade {challenger.priority} < {current.priority}) e volta ao "
                f"fim da fila {current.priority}",
            )

    def _dispatch(self, t: int) -> None:
        level = self._highest_ready()
        if level is None:
            return
        pid = self._ready[level].popleft()
        process = self._processes[pid]
        process.move(ProcessState.RUNNING, t)
        process.quantum_used = 0
        self._running = pid
        self._dispatches += 1
        switched = self._last_dispatched is not None and self._last_dispatched != pid
        if switched:
            self._context_switches += 1
        self._last_dispatched = pid
        note = " (troca de contexto)" if switched else ""
        self._log(t, pid, f"despacho de {_label(process)} (prioridade {level}){note}")
        self._publish("dispatched", pid=pid)

    def _after_tick(self, process: Process, now: int) -> None:
        if process.remaining == 0:
            process.move(ProcessState.DONE, now)
            self._running = None
            self._log(
                now,
                process.pid,
                f"{_label(process)} conclui (turnaround {now - process.arrival} ms)",
            )
            self._publish("finished", pid=process.pid)
            self._on_finished(process, now)
            return
        if self._after_cpu_tick(process, now):
            return
        if process.quantum_used >= self._quantum:
            self._quantum_expirations += 1
            self._requeue(process, now)
            self._log(
                now,
                process.pid,
                f"{_label(process)} esgota o quantum ({self._quantum} ms) e volta ao "
                f"fim da fila {process.priority}",
            )

    def _on_finished(self, process: Process, now: int) -> None:
        """Gancho chamado quando um processo conclui (ex.: liberar memória)."""

    def _requeue(self, process: Process, now: int) -> None:
        process.move(ProcessState.READY, now)
        process.quantum_used = 0
        self._ready[process.priority].append(process.pid)
        if self._running == process.pid:
            self._running = None

    def _block(self, process: Process, now: int, reason: str) -> None:
        process.move(ProcessState.BLOCKED, now)
        process.block_reason = reason
        process.quantum_used = 0
        if self._running == process.pid:
            self._running = None

    def _unblock(self, process: Process, now: int, reason: str) -> None:
        process.move(ProcessState.READY, now)
        self._ready[process.priority].append(process.pid)
        self._log(now, process.pid, f"{_label(process)} desbloqueia ({reason})")
        self._publish("unblocked", pid=process.pid)

    # --- auxiliares ---------------------------------------------------------------

    def _close_idle(self) -> None:
        """Registra o trecho ocioso que terminou, na posição em que começou."""
        if self._idle_since is None:
            return
        end = self._idle_since
        for time, pid in reversed(self._cpu):
            if pid is None:
                end = time + 1
                break
        self._trace.insert(
            self._idle_mark,
            TraceEvent(
                self._idle_since, None, f"CPU ociosa de {self._idle_since} a {end} ms"
            ),
        )
        self._idle_since = None

    def _get(self, pid: int) -> Process:
        try:
            return self._processes[pid]
        except KeyError:
            raise UnknownProcess(f"processo inexistente: PID {pid}") from None

    def _info(self, p: Process) -> ProcessInfo:
        return ProcessInfo(
            p.pid,
            p.name,
            p.priority,
            p.kind,
            p.state,
            p.arrival,
            p.burst,
            p.cpu_used,
            p.first_run,
            p.finished_at,
            p.block_reason,
            p.intervals_until(self.now),
        )

    def _log(self, time: int, pid: int | None, text: str) -> None:
        self._trace.append(TraceEvent(time, pid, text))

    def _publish(self, kind: str, **data: object) -> None:
        self._events.publish(EVENT_SOURCE, kind, **data)


def _label(process: Process) -> str:
    return f"P{process.pid} ({process.name})"
