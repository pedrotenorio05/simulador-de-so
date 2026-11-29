"""Serviço de E/S: fila de requisições do disco e escalonamento da cabeça.

As requisições chegam de duas formas:

- **do sistema de arquivos**, sem acoplamento: o serviço assina os eventos
  ``fs/...`` do barramento e converte os blocos envolvidos em requisições.
  O FS não conhece este serviço nem qualquer algoritmo de escalonamento;
- **manualmente**, por trilha ou por bloco (comando ``io_submit``), para
  experimentos com filas conhecidas.

As requisições se acumulam na fila e são atendidas em lote por
:meth:`IOService.schedule`, que move a cabeça segundo o algoritmo escolhido.

Mapeamento dos eventos do FS em requisições (um bloco por requisição):

=====================  =====================================================
evento                 requisições
=====================  =====================================================
``fs/file_created``    gravação dos blocos de controle (bloco de índice); o
                       conteúdo sintético não é gravado
``fs/file_written``    gravação dos blocos de controle e de todos os dados
``fs/file_read``       leitura dos blocos de controle e de todos os dados
``fs/compacted``       para cada bloco movido: leitura da origem e
                       gravação do destino
``fs/formatted``       descarta a fila (os blocos pertenciam ao disco antigo)
``memory/page_out``    gravação do slot de swap (página modificada removida)
``memory/page_in``     leitura do slot de swap (página trazida de volta)
=====================  =====================================================

O swap é uma partição nas últimas trilhas do disco (ver
:func:`simulador_so.io.disk.swap_track`). Como o mapeamento dos blocos do FS
cobre o disco inteiro, as duas áreas compartilham essas trilhas: é uma
simplificação, já que o interesse aqui é o movimento da cabeça.

Remover arquivos ou diretórios só altera metadados e não gera E/S.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from simulador_so.config import IOConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.events import Event, EventBus
from simulador_so.domain.validation import require_non_negative_int
from simulador_so.io.disk import HardDisk, swap_track, track_of_block
from simulador_so.io.models import (
    Direction,
    DiskRequest,
    MoveKind,
    Operation,
    ScheduleResult,
    SchedulingAlgorithm,
)
from simulador_so.io.scheduler import schedule

EVENT_SOURCE = "io"


@dataclass(frozen=True, slots=True)
class BlockDeviceInfo:
    """O que a E/S precisa saber do disco de blocos do FS."""

    total_blocks: int
    block_size: int


@dataclass(frozen=True, slots=True)
class IOStatus:
    tracks: int
    head: int
    direction: Direction
    default_algorithm: SchedulingAlgorithm
    total_blocks: int
    pending: tuple[DiskRequest, ...]
    batches: int
    served: int
    total_distance: int


class IOService:
    """Fila de requisições, cabeça do HDD e histórico de atendimentos."""

    def __init__(
        self,
        clock: SimulationClock,
        events: EventBus,
        config: IOConfig,
        block_device: Callable[[], BlockDeviceInfo],
    ) -> None:
        self._clock = clock
        self._events = events
        self._config = config
        self._block_device = block_device
        self._disk = HardDisk(config.tracks, config.initial_head, config.direction)
        self._pending: list[DiskRequest] = []
        self._history: list[ScheduleResult] = []
        self._next_id = 1
        events.subscribe(self._on_event)

    # --- consultas -------------------------------------------------------------

    @property
    def disk(self) -> HardDisk:
        return self._disk

    @property
    def pending(self) -> tuple[DiskRequest, ...]:
        return tuple(self._pending)

    @property
    def history(self) -> tuple[ScheduleResult, ...]:
        return tuple(self._history)

    def track_of_block(self, block: int) -> int:
        return track_of_block(
            block, self._block_device().total_blocks, self._disk.tracks
        )

    def status(self) -> IOStatus:
        return IOStatus(
            tracks=self._disk.tracks,
            head=self._disk.head,
            direction=self._disk.direction,
            default_algorithm=self._config.algorithm,
            total_blocks=self._block_device().total_blocks,
            pending=self.pending,
            batches=len(self._history),
            served=sum(len(result.served) for result in self._history),
            total_distance=sum(result.total_distance for result in self._history),
        )

    def preview(
        self,
        algorithm: SchedulingAlgorithm | None = None,
        *,
        head: int | None = None,
        direction: Direction | None = None,
    ) -> ScheduleResult:
        """Como a fila atual seria atendida, sem alterar nada."""
        start = self._disk.head if head is None else self._disk.validate_track(head)
        return schedule(
            algorithm or self._config.algorithm,
            self._pending,
            head=start,
            direction=direction or self._disk.direction,
            tracks=self._disk.tracks,
        )

    def compare(
        self, *, head: int | None = None, direction: Direction | None = None
    ) -> list[ScheduleResult]:
        """A fila atual atendida por cada algoritmo, sem alterar nada."""
        return [
            self.preview(algorithm, head=head, direction=direction)
            for algorithm in SchedulingAlgorithm
        ]

    # --- alterações ------------------------------------------------------------

    def submit(
        self,
        operation: Operation,
        *,
        track: int | None = None,
        block: int | None = None,
        origin: str = "manual",
        size: int | None = None,
    ) -> DiskRequest:
        """Enfileira uma requisição para uma trilha ou para um bloco do FS."""
        if (track is None) == (block is None):
            raise InvalidArgument("informe a trilha ou o bloco da requisição")
        device = self._block_device()
        if block is not None:
            require_non_negative_int(block, "bloco")
            resolved = self.track_of_block(block)
        else:
            assert track is not None
            resolved = self._disk.validate_track(track)
        request = DiskRequest(
            id=self._next_id,
            operation=operation,
            track=resolved,
            size=device.block_size if size is None else size,
            origin=origin,
            arrival_time=self._clock.now,
            block=block,
        )
        self._next_id += 1
        self._pending.append(request)
        self._events.publish(
            EVENT_SOURCE,
            "request_submitted",
            id=request.id,
            operation=operation.value,
            track=request.track,
            block=block,
            origin=origin,
        )
        return request

    def schedule(
        self,
        algorithm: SchedulingAlgorithm | None = None,
        *,
        head: int | None = None,
        direction: Direction | None = None,
    ) -> ScheduleResult:
        """Atende toda a fila e deixa a cabeça onde o algoritmo terminou.

        ``head`` e ``direction``, se informados, reposicionam a cabeça antes
        do atendimento (preparação de um experimento).
        """
        if head is not None or direction is not None:
            self._disk.position_head(
                self._disk.head if head is None else head, direction
            )
        result = self.preview(algorithm)
        self._disk._finish(result.final_head, result.final_direction)
        self._pending.clear()
        self._history.append(result)
        self._events.publish(
            EVENT_SOURCE,
            "scheduled",
            algorithm=result.algorithm.value,
            requests=tuple(r.id for r in result.served),
            path=result.path,
            total_distance=result.total_distance,
        )
        return result

    def clear(self) -> int:
        """Descarta a fila sem atendê-la; devolve quantas requisições saíram."""
        discarded = tuple(request.id for request in self._pending)
        self._pending.clear()
        if discarded:
            self._events.publish(EVENT_SOURCE, "cleared", requests=discarded)
        return len(discarded)

    def serve_next(
        self, algorithm: SchedulingAlgorithm | None = None
    ) -> tuple[DiskRequest, int] | None:
        """Atende só a próxima requisição que o algoritmo escolheria.

        Move a cabeça até ela (passando pela borda, no SCAN e no C-SCAN, se o
        algoritmo o fizer antes de atendê-la) e a retira da fila. Devolve a
        requisição e o deslocamento, ou ``None`` com a fila vazia. Usado pelo
        driver de disco da etapa 5, que atende uma requisição por vez.
        """
        if not self._pending:
            return None
        chosen = algorithm or self._config.algorithm
        plan = self.preview(chosen)
        distance = 0
        direction = self._disk.direction
        for movement in plan.movements:
            distance += movement.distance
            if movement.kind is MoveKind.LIMIT and chosen is SchedulingAlgorithm.SCAN:
                direction = direction.opposite
            if movement.request is not None:
                request = movement.request
                break
        else:  # pragma: no cover - toda fila não vazia atende alguém
            raise AssertionError("plano sem atendimento")
        self._disk._finish(request.track, direction)
        self._pending.remove(request)
        self._events.publish(
            EVENT_SOURCE,
            "dispatched",
            id=request.id,
            track=request.track,
            distance=distance,
            algorithm=chosen.value,
        )
        return request, distance

    def service_time(self, distance: int) -> int:
        """Duração do atendimento, em ms, pelo modelo de tempo do disco."""
        return -(-distance // self._config.tracks_per_ms) + self._config.transfer_ms

    def position_head(self, track: int, direction: Direction | None = None) -> None:
        self._disk.position_head(track, direction)

    # --- integração com o sistema de arquivos ----------------------------------

    def _on_event(self, event: Event) -> None:
        if event.source == "memory":
            self._on_memory_event(event)
            return
        if event.source != "fs":
            return
        if event.kind == "formatted":
            self.clear()
            return
        path = event.data.get("path")
        if event.kind == "compacted":
            for moved_path, old, new in _moves(event.data.get("moves")):
                for source, target in zip(old, new, strict=True):
                    if source != target:
                        origin = f"fs:{moved_path} (compactação)"
                        self.submit(Operation.READ, block=source, origin=origin)
                        self.submit(Operation.WRITE, block=target, origin=origin)
            return
        plans = {
            "file_created": (Operation.WRITE, ("overhead_blocks",), "criação"),
            "file_written": (
                Operation.WRITE,
                ("overhead_blocks", "data_blocks"),
                "gravação",
            ),
            "file_read": (
                Operation.READ,
                ("overhead_blocks", "data_blocks"),
                "leitura",
            ),
        }
        if event.kind not in plans:
            return
        operation, fields, label = plans[event.kind]
        for field_name in fields:
            for block in _blocks(event.data.get(field_name)):
                self.submit(operation, block=block, origin=f"fs:{path} ({label})")

    def _on_memory_event(self, event: Event) -> None:
        swap = {
            "page_out": (Operation.WRITE, "swap-out"),
            "page_in": (Operation.READ, "swap-in"),
        }
        if event.kind not in swap:
            return
        operation, label = swap[event.kind]
        slot, size = event.data.get("slot"), event.data.get("size")
        if not isinstance(slot, int) or not isinstance(size, int):
            return
        pid, page = event.data.get("pid"), event.data.get("page")
        self.submit(
            operation,
            track=swap_track(slot, self._disk.tracks),
            origin=f"memória: {label} do processo {pid}, página {page}, slot {slot}",
            size=size,
        )


def _blocks(value: object) -> Iterable[int]:
    if isinstance(value, tuple):
        return [item for item in value if isinstance(item, int)]
    return []


def _moves(value: object) -> list[tuple[str, tuple[int, ...], tuple[int, ...]]]:
    moves: list[tuple[str, tuple[int, ...], tuple[int, ...]]] = []
    if isinstance(value, tuple):
        for item in value:
            if isinstance(item, tuple) and len(item) == 3:
                path, old, new = item
                moves.append((str(path), tuple(_blocks(old)), tuple(_blocks(new))))
    return moves
