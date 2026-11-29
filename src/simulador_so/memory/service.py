"""Serviço de memória: ponto de entrada da CLI e, na etapa 5, dos processos.

Por enquanto cuida da região reservada contígua. Cada alteração publica um
evento ``memory/...`` no barramento.
"""

from dataclasses import dataclass

from simulador_so.config import FitStrategy, MemoryConfig
from simulador_so.domain.events import EventBus
from simulador_so.memory.reserved import Move, RegionReport, ReservedRegion, Segment

EVENT_SOURCE = "memory"


@dataclass(frozen=True, slots=True)
class MemoryLayout:
    """Mapa da RAM: onde fica cada região."""

    ram_size: int
    reserved_start: int
    reserved_end: int
    frames_start: int
    frames_end: int
    page_size: int
    first_frame: int
    frame_count: int

    @property
    def unused(self) -> int:
        """Bytes da RAM fora das duas regiões (lacunas do layout)."""
        reserved = self.reserved_end - self.reserved_start
        frames = self.frames_end - self.frames_start
        return self.ram_size - reserved - frames


class MemoryService:
    def __init__(self, events: EventBus, config: MemoryConfig) -> None:
        self._events = events
        self._config = config
        self._region = ReservedRegion(
            config.reserved_start, config.reserved_size, config.kernel_size, config.fit
        )

    @property
    def config(self) -> MemoryConfig:
        return self._config

    @property
    def region(self) -> ReservedRegion:
        return self._region

    def layout(self) -> MemoryLayout:
        c = self._config
        return MemoryLayout(
            c.ram_size,
            c.reserved_start,
            c.reserved_end,
            c.frames_start,
            c.frames_end,
            c.page_size,
            c.first_frame,
            c.frame_count,
        )

    # --- região reservada --------------------------------------------------------

    def reserved_report(self) -> RegionReport:
        return self._region.report()

    def reserve(self, name: str, size: int, *, fixed: bool = False) -> Segment:
        segment = self._region.allocate(name, size, fixed=fixed)
        self._publish(
            "segment_allocated",
            id=segment.id,
            name=segment.name,
            base=segment.base,
            size=segment.size,
            fixed=segment.fixed,
        )
        return segment

    def release(self, name: str) -> Segment:
        segment = self._region.release(name)
        self._publish(
            "segment_released",
            id=segment.id,
            name=segment.name,
            base=segment.base,
            size=segment.size,
        )
        return segment

    def compact(self) -> tuple[Move, ...]:
        moves = self._region.compact()
        self._publish(
            "compacted",
            moves=tuple((m.segment_id, m.old_base, m.new_base) for m in moves),
        )
        return moves

    def set_fit(self, fit: FitStrategy) -> None:
        self._region.set_fit(fit)

    def _publish(self, kind: str, **data: object) -> None:
        self._events.publish(EVENT_SOURCE, kind, **data)
