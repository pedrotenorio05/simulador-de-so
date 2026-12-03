"""Modelo de processo: estados, transições e registro de intervalos.

Ciclo de vida (§8.1)::

    NOVO ──chegada──▶ PRONTO ──despacho──▶ EXECUTANDO ──fim do burst──▶ CONCLUIDO
                        ▲   ◀──quantum ou preempção──┘    │
                        │                                  │ syscall ou mutex ocupado
                        └──────── fim da espera ─── BLOQUEADO ◀┘

Qualquer outra mudança é recusada com :class:`InvalidTransition`. Cada
mudança fecha o intervalo do estado anterior e abre o do novo. As métricas
são calculadas a partir desses intervalos, e não de fórmulas que ignorem
bloqueios (§8.6).
"""

from dataclasses import dataclass, field
from enum import Enum

from simulador_so.domain.errors import InvalidArgument, InvalidTransition
from simulador_so.io.models import Operation


class ProcessState(Enum):
    NEW = "NOVO"
    READY = "PRONTO"
    RUNNING = "EXECUTANDO"
    BLOCKED = "BLOQUEADO"
    DONE = "CONCLUIDO"


ALLOWED_TRANSITIONS: dict[ProcessState, frozenset[ProcessState]] = {
    ProcessState.NEW: frozenset({ProcessState.READY}),
    ProcessState.READY: frozenset({ProcessState.RUNNING}),
    ProcessState.RUNNING: frozenset(
        {ProcessState.READY, ProcessState.BLOCKED, ProcessState.DONE}
    ),
    ProcessState.BLOCKED: frozenset({ProcessState.READY}),
    ProcessState.DONE: frozenset(),
}


class ProcessKind(Enum):
    NORMAL = "normal"
    CRITICAL = "critical"

    @classmethod
    def parse(cls, text: str) -> "ProcessKind":
        aliases = {
            "normal": cls.NORMAL,
            "critical": cls.CRITICAL,
            "critico": cls.CRITICAL,
            "crítico": cls.CRITICAL,
        }
        try:
            return aliases[text.strip().lower()]
        except KeyError:
            raise InvalidArgument(
                f"tipo de processo desconhecido: {text!r} (opções: normal, critical)"
            ) from None


@dataclass(frozen=True, slots=True)
class Syscall:
    """Pedido de E/S feito depois de ``at`` ms de CPU consumidos.

    O alvo é uma trilha do HDD (``track``) ou um bloco do sistema de arquivos
    (``block``), que o serviço de E/S traduz para a trilha.
    """

    at: int
    operation: Operation
    track: int | None = None
    block: int | None = None

    def target(self) -> str:
        return f"trilha {self.track}" if self.block is None else f"bloco {self.block}"


@dataclass(frozen=True, slots=True)
class SyncOp:
    """``lock``/``unlock`` de um mutex depois de ``at`` ms de CPU consumidos."""

    at: int
    acquire: bool
    mutex: str

    def __str__(self) -> str:
        return f"{'lock' if self.acquire else 'unlock'} {self.mutex} em {self.at} ms"


@dataclass(frozen=True, slots=True)
class PageReference:
    page: int
    write: bool = False

    def __str__(self) -> str:
        return f"{self.page}{'w' if self.write else ''}"


@dataclass(frozen=True, slots=True)
class StateInterval:
    """O processo ficou em ``state`` durante ``[start, end)``."""

    state: ProcessState
    start: int
    end: int

    @property
    def duration(self) -> int:
        return self.end - self.start


@dataclass(slots=True)
class Process:
    """Tarefa escalonável: uma thread, no modelo do Linux.

    Cada thread tem o seu identificador (``pid``, que é o TID) e pertence a um
    processo, identificado por ``tgid`` (*thread group id*). O PID do processo
    é o TID da sua thread principal, então numa thread principal
    ``pid == tgid``. As threads de um processo dividem o espaço de
    endereçamento e a memória; cada uma tem estado, burst, referências de
    página, syscalls e mutex próprios. Um processo de uma única thread é,
    portanto, uma única tarefa, como antes.
    """

    pid: int
    name: str
    priority: int
    kind: ProcessKind
    arrival: int
    burst: int
    created_at: int
    state: ProcessState = ProcessState.NEW
    cpu_used: int = 0
    quantum_used: int = 0
    first_run: int | None = None
    finished_at: int | None = None
    block_reason: str | None = None
    memory: int | None = None
    refs: tuple[PageReference, ...] = ()
    syscalls: tuple[Syscall, ...] = ()
    sync: tuple[SyncOp, ...] = ()
    segment: str | None = None
    accesses: int = 0
    faults: int = 0
    tgid: int = 0
    intervals: list[StateInterval] = field(default_factory=list)
    _since: int = 0

    def __post_init__(self) -> None:
        self._since = self.created_at
        if self.tgid == 0:
            self.tgid = self.pid

    @property
    def is_main_thread(self) -> bool:
        return self.pid == self.tgid

    @property
    def remaining(self) -> int:
        return self.burst - self.cpu_used

    def move(self, target: ProcessState, now: int) -> None:
        """Muda de estado em ``now``, fechando o intervalo do estado atual."""
        if target not in ALLOWED_TRANSITIONS[self.state]:
            raise InvalidTransition(
                f"transição inválida para o processo {self.pid}: "
                f"{self.state.value} → {target.value}"
            )
        if now < self._since:
            raise InvalidTransition(
                f"transição no passado para o processo {self.pid} "
                f"({now} < {self._since})"
            )
        if now > self._since:
            self.intervals.append(StateInterval(self.state, self._since, now))
        self.state = target
        self._since = now
        if target is ProcessState.RUNNING and self.first_run is None:
            self.first_run = now
        if target is ProcessState.DONE:
            self.finished_at = now
        if target is not ProcessState.BLOCKED:
            self.block_reason = None

    def intervals_until(self, now: int) -> tuple[StateInterval, ...]:
        """Intervalos fechados mais o estado atual até ``now``."""
        current = (
            (StateInterval(self.state, self._since, now),)
            if now > self._since and self.state is not ProcessState.DONE
            else ()
        )
        return (*self.intervals, *current)

    def time_in(self, state: ProcessState, now: int) -> int:
        return sum(i.duration for i in self.intervals_until(now) if i.state is state)
