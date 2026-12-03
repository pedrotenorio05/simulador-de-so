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

Threads: o escalonador opera sobre **threads**, no modelo do Linux. Cada
thread tem o seu identificador (TID); o PID de um processo é o TID da sua
thread principal. ``create`` cria um processo com a thread principal;
``create_thread`` acrescenta threads a ele. As threads de um processo
dividem a memória (o espaço de endereçamento paginado ou o segmento), que só
é liberada quando a última delas termina, e disputam mutexes entre si como
quaisquer outras.

Convenções:

- **troca de contexto**: cada despacho de um processo diferente do último que
  executou. O primeiro despacho não conta, e a CPU ociosa não é uma entidade:
  "P1 → ociosa → P1" não é troca; "P1 → ociosa → P2" é uma troca. As trocas
  entre threads do **mesmo** processo são contadas também à parte: num SO
  real elas são mais baratas, porque não trocam o espaço de endereçamento;
- **janela observada** (para a utilização): da primeira chegada até a última
  conclusão (ou até agora, se ainda há processos ativos);
- empates (mesma chegada, mesma prioridade) são resolvidos pelo PID.

Integração com as outras etapas (§9):

- **memória**: um processo ``normal`` com ``memory`` recebe um espaço de
  endereçamento paginado (etapa 4) na criação; a cada ms de CPU ele acessa a
  próxima página da sua sequência de referências, pelo gerenciador de
  memória (LRU, page faults e swap). Um processo ``critical`` com ``memory``
  recebe um segmento contíguo na região reservada e não tem paginação. A
  memória é liberada na conclusão. O tratamento do page fault não bloqueia o
  processo: as requisições de swap vão para a fila do disco, mas o processo
  segue executando (simplificação);
- **E/S**: uma syscall, depois de ``at`` ms de CPU, submete uma requisição ao
  serviço de E/S e leva o processo a BLOQUEADO. O driver de disco
  (:class:`~simulador_so.io.driver.DiskDriver`) atende a fila uma requisição
  por vez; a conclusão dele, e só ela, devolve o processo a PRONTO.

- **sincronização**: ``lock``/``unlock`` de mutex em pontos do burst
  (:mod:`simulador_so.processes.sync`); disputar um mutex ocupado bloqueia o
  processo até receber a posse.

Se nenhum processo pode progredir (todos bloqueados, sem E/S pendente nem
chegadas futuras, como num deadlock), a execução para com
:class:`SimulationStalled`.

Não há envelhecimento (*aging*): um processo de prioridade baixa pode esperar
indefinidamente enquanto houver processos mais prioritários (*starvation*).
"""

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from simulador_so.config import (
    MAX_PRIORITY_LEVEL,
    MAX_QUANTUM,
    MIN_PRIORITY_LEVEL,
    ProcessConfig,
)
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    InvalidArgument,
    SimulationStalled,
    UnknownProcess,
)
from simulador_so.domain.events import EventBus
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)
from simulador_so.io.driver import DiskDriver
from simulador_so.io.service import IOService
from simulador_so.memory.paging import AccessResult
from simulador_so.memory.segmentation import SegmentSpec
from simulador_so.memory.service import MemoryService
from simulador_so.processes.models import (
    PageReference,
    Process,
    ProcessKind,
    ProcessState,
    StateInterval,
    SyncOp,
    Syscall,
)
from simulador_so.processes.sync import MutexTable, validate_mutex_name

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
    memory: int | None = None
    refs: tuple[PageReference, ...] = ()
    syscalls: tuple[Syscall, ...] = ()
    segment: str | None = None
    sync: tuple[SyncOp, ...] = ()
    tgid: int = 0
    threads: tuple[int, ...] = ()
    """Na thread principal: os TIDs de todas as threads do processo."""

    @property
    def remaining(self) -> int:
        return self.burst - self.cpu_used

    @property
    def is_main_thread(self) -> bool:
        return self.pid == self.tgid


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
    accesses: int = 0
    faults: int = 0
    tgid: int = 0


@dataclass(frozen=True, slots=True)
class GroupMetrics:
    """Métricas de um processo inteiro, somando as suas threads."""

    pid: int
    name: str
    threads: int
    arrival: int
    finished_at: int | None
    turnaround: int | None
    waiting: int
    response: int | None
    cpu_time: int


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
    thread_switches: int = 0
    """Trocas de contexto entre threads do mesmo processo (subconjunto)."""
    groups: tuple[GroupMetrics, ...] = ()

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
        self,
        clock: SimulationClock,
        events: EventBus,
        config: ProcessConfig,
        *,
        memory: MemoryService | None = None,
        io: IOService | None = None,
        driver: DiskDriver | None = None,
    ) -> None:
        self._clock = clock
        self._events = events
        self._memory = memory
        self._io = io
        self._driver = driver
        self._waiting: dict[int, int] = {}  # requisição de E/S → PID que espera
        self._mutexes = MutexTable()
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
        self._thread_switches = 0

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
    def mutexes(self) -> MutexTable:
        return self._mutexes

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
        per_process = [self._metrics_of(p) for p in self._processes.values()]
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
            self._thread_switches,
            tuple(self._group_metrics(m) for m in per_process if m.pid == m.tgid),
        )

    def _group_metrics(self, leader: ProcessMetrics) -> GroupMetrics:
        members = [self._metrics_of(t) for t in self._group(leader.pid)]
        finished = (
            None
            if any(m.finished_at is None for m in members)
            else max(m.finished_at or 0 for m in members)
        )
        firsts = [m.response for m in members if m.response is not None]
        return GroupMetrics(
            leader.pid,
            leader.name,
            len(members),
            leader.arrival,
            finished,
            None if finished is None else finished - leader.arrival,
            sum(m.waiting for m in members),
            min(firsts) if firsts else None,
            sum(m.cpu_time for m in members),
        )

    def _metrics_of(self, p: Process) -> ProcessMetrics:
        now = self.now
        return ProcessMetrics(
            p.pid,
            p.name,
            p.arrival,
            p.finished_at,
            None if p.finished_at is None else p.finished_at - p.arrival,
            p.time_in(ProcessState.READY, now),
            None if p.first_run is None else p.first_run - p.arrival,
            p.time_in(ProcessState.RUNNING, now),
            p.time_in(ProcessState.BLOCKED, now),
            p.accesses,
            p.faults,
            p.tgid,
        )

    def _group(self, pid: int) -> list[Process]:
        """As threads do processo ``pid``, a principal primeiro."""
        return [p for p in self._processes.values() if p.tgid == pid]

    def check(self) -> None:
        """Invariantes do escalonador (§11.2). Falha com ``AssertionError``.

        - cada processo está em exatamente um estado, coerente com as filas:
          PRONTO ⇔ presente uma única vez, na fila da sua prioridade;
        - no máximo um EXECUTANDO, que é o ``running``, e fora das filas;
        - CONCLUIDO nunca volta à fila e consumiu o burst inteiro;
        - BLOQUEADO tem uma causa que ainda o prende (E/S pendente ou fila de
          um mutex);
        - os intervalos de estado são contíguos e cobrem desde a criação;
        - o dono de um mutex é um processo vivo.
        """
        queued: dict[int, int] = {}
        for level, queue in self._ready.items():
            for pid in queue:
                assert pid not in queued, f"P{pid} em duas posições de fila"
                queued[pid] = level
        running = [
            p for p in self._processes.values() if p.state is ProcessState.RUNNING
        ]
        assert len(running) <= 1, "mais de um processo executando"
        assert self._running == (running[0].pid if running else None)
        waiting = set(self._waiting.values())
        mutex_waiters = {
            pid: info.name for info in self._mutexes.info() for pid in info.waiters
        }
        for p in self._processes.values():
            if p.state is ProcessState.READY:
                assert queued.get(p.pid) == p.priority, f"P{p.pid} fora da sua fila"
            else:
                assert p.pid not in queued, f"P{p.pid} ({p.state.value}) numa fila"
            if p.state is ProcessState.DONE:
                assert p.cpu_used == p.burst and p.finished_at is not None
            else:
                assert p.cpu_used < p.burst, f"P{p.pid} passou do burst"
            if p.state is ProcessState.BLOCKED:
                assert p.block_reason is not None
                if p.block_reason.startswith("mutex "):
                    assert mutex_waiters.get(p.pid) == p.block_reason[6:]
                else:
                    assert p.pid in waiting, f"P{p.pid} bloqueado sem E/S pendente"
            else:
                assert p.pid not in waiting and p.pid not in mutex_waiters
            cursor = p.created_at
            for interval in p.intervals_until(self.now):
                assert interval.start == cursor and interval.end > interval.start
                cursor = interval.end
        for p in self._processes.values():
            leader = self._processes.get(p.tgid)
            assert leader is not None and leader.is_main_thread, f"T{p.pid} órfã"
            assert p.priority == leader.priority and p.kind is leader.kind
        for info in self._mutexes.info():
            if info.owner is not None:
                assert self._processes[info.owner].state is not ProcessState.DONE
        self._mutexes.check()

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
        memory: int | None = None,
        refs: Sequence[PageReference] = (),
        syscalls: Sequence[Syscall] = (),
        sync: Sequence[SyncOp] = (),
        segments: Sequence[SegmentSpec] = (),
    ) -> ProcessInfo:
        """Cria um processo que chega ``arrival`` ms depois de agora.

        Um processo crítico recebe uma tabela de segmentos na região
        reservada: com ``memory``, um segmento ``dados``; com ``segments``,
        um por item (código, dados, pilha...).

        Valida tudo antes de reservar memória; se a reserva falhar, o processo
        não é criado.
        """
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
        refs, syscalls = tuple(refs), tuple(sorted(syscalls, key=lambda s: s.at))
        sync = tuple(sorted(sync, key=lambda op: op.at))
        segments = tuple(segments)
        if segments:
            if kind is not ProcessKind.CRITICAL:
                raise InvalidArgument(
                    "só processos críticos usam tabela de segmentos (--kind critical)"
                )
            if memory is not None:
                raise InvalidArgument("use --memory ou --segments, não os dois")
            memory = sum(spec.size for spec in segments)
        self._validate_profile(kind, burst, memory, refs, syscalls)
        self._validate_sync(burst, syscalls, sync)
        pid = self._free_pid()
        segment = self._allocate_memory(pid, kind, memory, segments)
        process = Process(
            pid=pid,
            name=name,
            priority=priority,
            kind=kind,
            arrival=self.now + arrival,
            burst=burst,
            created_at=self.now,
            memory=memory,
            refs=refs,
            syscalls=syscalls,
            sync=sync,
            segment=segment,
        )
        self._next_pid = pid + 1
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

    def create_thread(
        self,
        pid: int,
        name: str,
        burst: int,
        *,
        refs: Sequence[PageReference] = (),
        syscalls: Sequence[Syscall] = (),
        sync: Sequence[SyncOp] = (),
    ) -> ProcessInfo:
        """Cria uma thread no processo ``pid`` (como ``pthread_create``).

        A thread herda prioridade, tipo e memória do processo e fica pronta
        na chegada dele (ou agora, se ele já chegou). Recebe um TID novo, do
        mesmo espaço de numeração dos PIDs.
        """
        leader = self._get(pid)
        if not leader.is_main_thread:
            raise InvalidArgument(
                f"T{pid} é uma thread do processo {leader.tgid}: informe o PID "
                "do processo"
            )
        if all(t.state is ProcessState.DONE for t in self._group(pid)):
            raise InvalidArgument(f"o processo {pid} já terminou")
        if not name or len(name) > MAX_NAME_LENGTH or not name.isprintable():
            raise InvalidArgument(f"nome de thread inválido: {name!r}")
        require_positive_int(burst, "burst")
        if burst > MAX_BURST:
            raise InvalidArgument(f"burst acima de {MAX_BURST} ms")
        refs, syscalls = tuple(refs), tuple(sorted(syscalls, key=lambda s: s.at))
        sync = tuple(sorted(sync, key=lambda op: op.at))
        self._validate_profile(leader.kind, burst, leader.memory, refs, syscalls)
        self._validate_sync(burst, syscalls, sync)
        tid = self._free_pid()
        thread = Process(
            pid=tid,
            name=name,
            priority=leader.priority,
            kind=leader.kind,
            arrival=max(self.now, leader.arrival),
            burst=burst,
            created_at=self.now,
            refs=refs,
            syscalls=syscalls,
            sync=sync,
            tgid=pid,
        )
        self._next_pid = tid + 1
        self._processes[tid] = thread
        self._publish("thread_created", pid=pid, tid=tid, name=name, burst=burst)
        return self._info(thread)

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
            if ticks is None and until is None:
                self._check_stalled()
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
            self._on_cpu_tick(process, t)  # pode falhar (ex.: swap cheio) sem efeito
            process.cpu_used += 1
            process.quantum_used += 1
            self._cpu.append((t, running))
        self._clock.advance(1)
        if running is not None and self._running == running:
            self._after_tick(self._processes[running], t + 1)

    def _before_tick(self, t: int) -> None:
        """Conclusões e despachos do disco no início do tick."""
        if self._driver is None:
            return
        completions, dispatched = self._driver.tick(t)
        for completion in completions:
            pid = self._waiting.pop(completion.request_id, None)
            if pid is None:
                continue
            self._log(
                t,
                None,
                f"disco: requisição #{completion.request_id} {completion.detail}",
            )
            process = self._processes[pid]
            reason = (
                f"E/S #{completion.request_id} concluída"
                if completion.ok
                else f"E/S #{completion.request_id} descartada, sem dados"
            )
            self._unblock(process, t, reason)
        if dispatched is not None and dispatched.request.id in self._waiting:
            self._log(
                t,
                self._waiting[dispatched.request.id],
                f"disco: inicia a requisição #{dispatched.request.id} (trilha "
                f"{dispatched.request.track}, deslocamento de {dispatched.distance} "
                f"trilhas): conclusão em {dispatched.completes_at} ms",
            )

    def _on_cpu_tick(self, process: Process, t: int) -> None:
        """Acesso à memória do ms de CPU que começa em ``t``."""
        if not process.refs or self._memory is None:
            return
        paging = self._memory.paging
        ref = process.refs[process.cpu_used % len(process.refs)]
        result = paging.access(
            process.tgid, ref.page * paging.page_size, write=ref.write
        )
        process.accesses += 1
        if result.fault:
            process.faults += 1
        self._log(t, process.pid, describe_memory_access(result, _short(process)))

    def _after_cpu_tick(self, process: Process, now: int) -> bool:
        """Mutex ou syscall marcados para este ponto do burst."""
        op = next((op for op in process.sync if op.at == process.cpu_used), None)
        if op is not None:
            return self._synchronize(process, op, now)
        return self._syscall(process, now)

    def _synchronize(self, process: Process, op: SyncOp, now: int) -> bool:
        if not op.acquire:
            heir = self._mutexes.unlock(op.mutex, process.pid)
            if heir is None:
                self._log(
                    now, process.pid, f"{_label(process)} libera o mutex {op.mutex}"
                )
            else:
                self._log(
                    now,
                    process.pid,
                    f"{_label(process)} libera o mutex {op.mutex}; a posse passa a "
                    f"{_short(self._processes[heir])}, o primeiro da fila",
                )
                self._unblock(self._processes[heir], now, f"recebeu o mutex {op.mutex}")
            self._publish("unlocked", pid=process.pid, mutex=op.mutex, heir=heir)
            return False
        if self._mutexes.lock(op.mutex, process.pid):
            self._log(now, process.pid, f"{_label(process)} adquire o mutex {op.mutex}")
            self._publish("locked", pid=process.pid, mutex=op.mutex)
            return False
        owner = self._mutexes.owner(op.mutex)
        self._block(process, now, f"mutex {op.mutex}")
        self._log(
            now,
            process.pid,
            f"{_label(process)} tenta o mutex {op.mutex}, ocupado por "
            f"{self._who(owner)}: BLOQUEADO na fila do mutex",
        )
        self._publish("blocked", pid=process.pid, reason="mutex", mutex=op.mutex)
        return True

    def _syscall(self, process: Process, now: int) -> bool:
        """Syscall marcada para este ponto do burst: submete a E/S e bloqueia."""
        syscall = next((s for s in process.syscalls if s.at == process.cpu_used), None)
        if syscall is None or self._io is None:
            return False
        request = self._io.submit(
            syscall.operation,
            track=syscall.track,
            block=syscall.block,
            origin=f"P{process.pid} ({process.name}): syscall",
        )
        self._waiting[request.id] = process.pid
        self._block(process, now, f"E/S #{request.id}")
        where = (
            f"trilha {request.track}"
            if syscall.block is None
            else f"bloco {syscall.block}, na trilha {request.track}"
        )
        self._log(
            now,
            process.pid,
            f"{_label(process)} faz syscall de {syscall.operation.value} "
            f"({where}) → requisição #{request.id}; BLOQUEADO",
        )
        self._publish("blocked", pid=process.pid, reason="io", request=request.id)
        return True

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
        previous = self._last_dispatched
        switched = previous is not None and previous != pid
        same_process = (
            switched
            and previous is not None
            and self._processes[previous].tgid == process.tgid
        )
        if switched:
            self._context_switches += 1
        if same_process:
            self._thread_switches += 1
        self._last_dispatched = pid
        if same_process:
            note = " (troca de contexto entre threads do mesmo processo)"
        elif switched:
            note = " (troca de contexto)"
        else:
            note = ""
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
        """Libera a memória quando a última thread do processo conclui."""
        if self._memory is None:
            return
        if any(t.state is not ProcessState.DONE for t in self._group(process.tgid)):
            return
        process = self._processes[process.tgid]
        if process.segment is not None:
            table = self._memory.segmentation.destroy(process.segment)
            text = (
                f"segmento {process.segment} liberado"
                if len(table) == 1
                else f"tabela de segmentos de {process.segment} liberada "
                f"({len(table)} segmentos)"
            )
            self._log(now, process.pid, text)
        elif process.memory is not None:
            info = self._memory.paging.destroy(process.pid)
            self._log(
                now,
                process.pid,
                f"espaço de endereçamento liberado ({info.resident} moldura(s))",
            )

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

    # --- perfil e memória -----------------------------------------------------

    def _validate_profile(
        self,
        kind: ProcessKind,
        burst: int,
        memory: int | None,
        refs: tuple[PageReference, ...],
        syscalls: tuple[Syscall, ...],
    ) -> None:
        if memory is not None:
            require_positive_int(memory, "memória")
            if self._memory is None:
                raise InvalidArgument("este simulador não tem gerenciador de memória")
        if refs:
            if kind is ProcessKind.CRITICAL:
                raise InvalidArgument(
                    "processos críticos usam a região reservada contígua, sem "
                    "paginação: não aceitam referências a páginas"
                )
            if memory is None:
                raise InvalidArgument("referências a páginas exigem --memory")
            assert self._memory is not None
            pages = -(-memory // self._memory.paging.page_size)
            for ref in refs:
                if not 0 <= ref.page < pages:
                    raise InvalidArgument(
                        f"página {ref.page} fora do espaço do processo "
                        f"(0 a {pages - 1})"
                    )
        seen: set[int] = set()
        for syscall in syscalls:
            if not 1 <= syscall.at < burst:
                raise InvalidArgument(
                    f"syscall em {syscall.at} ms de CPU: deve ficar entre 1 e "
                    f"{burst - 1} (antes do fim do burst)"
                )
            if syscall.at in seen:
                raise InvalidArgument(f"duas syscalls em {syscall.at} ms de CPU")
            seen.add(syscall.at)
            if (syscall.track is None) == (syscall.block is None):
                raise InvalidArgument("cada syscall precisa de uma trilha ou um bloco")
            if self._io is None:
                raise InvalidArgument("este simulador não tem serviço de E/S")
            if syscall.track is not None:
                self._io.disk.validate_track(syscall.track)

    def _validate_sync(
        self, burst: int, syscalls: tuple[Syscall, ...], sync: tuple[SyncOp, ...]
    ) -> None:
        """Cada ``lock`` tem seu ``unlock`` antes do fim, na ordem certa, e um
        ponto do burst tem no máximo um evento (mutex ou syscall)."""
        points = {s.at for s in syscalls}
        held: set[str] = set()
        for op in sync:
            validate_mutex_name(op.mutex)
            if not 1 <= op.at < burst:
                raise InvalidArgument(
                    f"{op}: deve ficar entre 1 e {burst - 1} ms de CPU"
                )
            if op.at in points:
                raise InvalidArgument(
                    f"dois eventos em {op.at} ms de CPU (mutex e syscall ou dois "
                    "mutexes): use pontos diferentes"
                )
            points.add(op.at)
            if op.acquire:
                if op.mutex in held:
                    raise InvalidArgument(f"{op}: o mutex já está com o processo")
                held.add(op.mutex)
            else:
                if op.mutex not in held:
                    raise InvalidArgument(f"{op}: o processo não tem esse mutex")
                held.discard(op.mutex)
        if held:
            names = ", ".join(sorted(held))
            raise InvalidArgument(f"mutex não liberado antes do fim do burst: {names}")

    def _free_pid(self) -> int:
        """Próximo PID livre, sem colidir com espaços criados por ``mem_create``."""
        pid = self._next_pid
        if self._memory is not None:
            taken = set(self._memory.paging.pids())
            names = {segment.name for segment in self._memory.region.segments}
            names |= set(self._memory.segmentation.owners())
            while pid in taken or f"P{pid}" in names:
                pid += 1
        return pid

    def _allocate_memory(
        self,
        pid: int,
        kind: ProcessKind,
        memory: int | None,
        segments: tuple[SegmentSpec, ...] = (),
    ) -> str | None:
        if memory is None or self._memory is None:
            return None
        if kind is ProcessKind.CRITICAL:
            owner = f"P{pid}"
            if segments:
                self._memory.segmentation.create(owner, segments)
            else:  # um só segmento, com o nome do processo na região
                spec = SegmentSpec("dados", memory)
                self._memory.segmentation.create(owner, [spec], region_names=[owner])
            return owner
        self._memory.paging.create(pid, memory)
        return None

    def _check_stalled(self) -> None:
        if self._running is not None or any(self._ready.values()):
            return
        if any(p.state is ProcessState.NEW for p in self._processes.values()):
            return
        if self._driver is not None and self._driver.busy():
            return
        blocked = [
            p for p in self._processes.values() if p.state is ProcessState.BLOCKED
        ]
        if blocked:
            detail = ", ".join(self._waiting_for(p) for p in blocked)
            raise SimulationStalled(
                f"nenhum processo pode progredir em {self.now} ms (deadlock?): "
                f"bloqueados sem nada que os libere: {detail}"
            )

    def _who(self, pid: int | None) -> str:
        return "?" if pid is None else _short(self._processes[pid])

    def _waiting_for(self, process: Process) -> str:
        reason = process.block_reason or "?"
        if reason.startswith("mutex "):
            owner = self._mutexes.owner(reason.removeprefix("mutex "))
            if owner is not None:
                return f"{_short(process)} espera o {reason}, com {self._who(owner)}"
        return f"{_short(process)} ({reason})"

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
            p.memory,
            p.refs,
            p.syscalls,
            p.segment,
            p.sync,
            p.tgid,
            tuple(t.pid for t in self._group(p.pid)) if p.is_main_thread else (),
        )

    def _log(self, time: int, pid: int | None, text: str) -> None:
        self._trace.append(TraceEvent(time, pid, text))

    def _publish(self, kind: str, **data: object) -> None:
        self._events.publish(EVENT_SOURCE, kind, **data)


def describe_memory_access(result: AccessResult, who: str | None = None) -> str:
    t = result.translation
    kind = "escrita" if result.write else "leitura"
    head = f"{who or f'P{t.pid}'} acessa a página {t.page} ({kind})"
    if not result.fault:
        return f"{head}: acerto, moldura {t.frame}"
    details = [f"page fault → moldura {t.frame}"]
    eviction = result.eviction
    if eviction is not None:
        saved = ", gravada no swap" if eviction.saved_to_swap else ""
        details.append(f"vítima: PID {eviction.pid}, página {eviction.page}{saved}")
    if result.loaded_from_swap is not None:
        details.append(f"lida do swap, slot {result.loaded_from_swap}")
    return f"{head}: " + "; ".join(details)


def _short(process: Process) -> str:
    """``P1`` para a thread principal; ``T5 de P1`` para as demais."""
    if process.is_main_thread:
        return f"P{process.pid}"
    return f"T{process.pid} de P{process.tgid}"


def _label(process: Process) -> str:
    return f"{_short(process)} ({process.name})"
