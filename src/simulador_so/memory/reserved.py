"""Região reservada contígua: alocação por intervalos, liberação e compactação.

Cada **segmento** é um intervalo ``[base, base + tamanho)`` dentro da região.
O núcleo ocupa o início dela e é **fixo e protegido**: não sai do lugar na
compactação e não pode ser liberado. Um processo crítico pode pedir um
segmento fixo (``fixed=True``), que a compactação também não move; os demais
são **realocáveis**.

Escolha do intervalo livre:

- **first-fit**: o primeiro intervalo livre, em ordem de endereço, que caiba;
- **best-fit**: o menor intervalo livre que caiba; empates vão para o de menor
  endereço.

Um pedido falha quando o maior intervalo livre é menor que ele, mesmo que a
soma dos livres bastasse: é a **fragmentação externa**, medida como
``1 − maior_livre / total_livre``.

Na compactação, os segmentos fixos ficam onde estão e dividem a região em
lacunas. Os realocáveis, em ordem de endereço, vão um a um para a primeira
lacuna em que caibam, logo após o que já foi colocado nela; isso pode
levá-los para antes de um fixo. Cada um sempre cabe pelo menos na lacuna em
que já estava, então a compactação nunca falha.

Como os segmentos são identificados pelo número (``id``), e não pelo
endereço, quem guarda referências a eles continua válido: só a ``base``
muda, e cada mudança é devolvida como :class:`Move`.
"""

from dataclasses import dataclass, replace

from simulador_so.config import FitStrategy
from simulador_so.domain.errors import (
    FixedSegment,
    InsufficientContiguousMemory,
    InvalidArgument,
    SegmentNotFound,
)
from simulador_so.domain.units import format_bytes
from simulador_so.domain.validation import require_positive_int

KERNEL_NAME = "núcleo"
MAX_NAME_LENGTH = 32


@dataclass(frozen=True, slots=True)
class Segment:
    id: int
    name: str
    base: int
    size: int
    fixed: bool = False
    protected: bool = False
    """Protegido: não pode ser liberado (só o núcleo)."""

    @property
    def end(self) -> int:
        return self.base + self.size


@dataclass(frozen=True, slots=True)
class Interval:
    start: int
    size: int

    @property
    def end(self) -> int:
        return self.start + self.size


@dataclass(frozen=True, slots=True)
class Move:
    segment_id: int
    name: str
    old_base: int
    new_base: int
    size: int


@dataclass(frozen=True, slots=True)
class RegionReport:
    start: int
    size: int
    fit: FitStrategy
    segments: tuple[Segment, ...]
    free: tuple[Interval, ...]

    @property
    def end(self) -> int:
        return self.start + self.size

    @property
    def used(self) -> int:
        return sum(segment.size for segment in self.segments)

    @property
    def total_free(self) -> int:
        return sum(interval.size for interval in self.free)

    @property
    def largest_free(self) -> int:
        return max((interval.size for interval in self.free), default=0)

    @property
    def external_fragmentation(self) -> float:
        """Fração do espaço livre fora do maior intervalo (0 = nenhuma)."""
        if self.total_free == 0:
            return 0.0
        return 1 - self.largest_free / self.total_free


class ReservedRegion:
    def __init__(
        self, start: int, size: int, kernel_size: int, fit: FitStrategy
    ) -> None:
        self._start = start
        self._size = size
        self._fit = fit
        self._segments: list[Segment] = []
        self._next_id = 1
        if kernel_size:
            self._segments.append(
                Segment(0, KERNEL_NAME, start, kernel_size, fixed=True, protected=True)
            )

    # --- consultas ---------------------------------------------------------------

    @property
    def fit(self) -> FitStrategy:
        return self._fit

    @property
    def segments(self) -> tuple[Segment, ...]:
        return tuple(self._segments)

    def segment(self, name: str) -> Segment:
        for segment in self._segments:
            if segment.name == name:
                return segment
        raise SegmentNotFound(f"segmento inexistente na região reservada: {name!r}")

    def free_intervals(self) -> tuple[Interval, ...]:
        intervals = []
        cursor = self._start
        for segment in self._segments:
            if segment.base > cursor:
                intervals.append(Interval(cursor, segment.base - cursor))
            cursor = segment.end
        if cursor < self._start + self._size:
            intervals.append(Interval(cursor, self._start + self._size - cursor))
        return tuple(intervals)

    def report(self) -> RegionReport:
        return RegionReport(
            self._start, self._size, self._fit, self.segments, self.free_intervals()
        )

    def check(self) -> None:
        """Invariantes: segmentos dentro da região, sem sobreposição, e
        livres + ocupados = capacidade. Falha com ``AssertionError``."""
        cursor = self._start
        for segment in self._segments:
            assert segment.size > 0, segment
            assert segment.base >= cursor, f"sobreposição em {segment}"
            cursor = segment.end
        assert cursor <= self._start + self._size, "segmento fora da região"
        report = self.report()
        assert report.used + report.total_free == self._size
        assert len({s.name for s in self._segments}) == len(self._segments)

    # --- alterações ------------------------------------------------------------------

    def set_fit(self, fit: FitStrategy) -> None:
        self._fit = fit

    def allocate(self, name: str, size: int, *, fixed: bool = False) -> Segment:
        """Reserva ``size`` bytes contíguos; nada muda se não houver espaço."""
        require_positive_int(size, "tamanho")
        self._validate_name(name)
        free = self.free_intervals()
        candidates = [interval for interval in free if interval.size >= size]
        if not candidates:
            total = sum(interval.size for interval in free)
            largest = max((interval.size for interval in free), default=0)
            reason = (
                f"há {format_bytes(total, exact=True)} livres no total, mas "
                "espalhados (fragmentação externa; mem_compact os junta)"
                if total >= size
                else f"só há {format_bytes(total, exact=True)} livres na região"
            )
            raise InsufficientContiguousMemory(
                f"não há {format_bytes(size, exact=True)} contíguos na região "
                f"reservada: o maior intervalo livre tem "
                f"{format_bytes(largest, exact=True)}; {reason}"
            )
        if self._fit is FitStrategy.BEST_FIT:
            chosen = min(candidates, key=lambda i: (i.size, i.start))
        else:
            chosen = candidates[0]
        segment = Segment(self._next_id, name, chosen.start, size, fixed=fixed)
        self._next_id += 1
        self._segments.append(segment)
        self._segments.sort(key=lambda s: s.base)
        return segment

    def release(self, name: str) -> Segment:
        segment = self.segment(name)
        if segment.protected:
            raise FixedSegment(
                f"o segmento {name!r} é protegido e não pode ser liberado"
            )
        self._segments.remove(segment)
        return segment

    def compact(self) -> tuple[Move, ...]:
        """Junta o espaço livre movendo só os segmentos realocáveis."""
        fixed = [segment for segment in self._segments if segment.fixed]
        # lacunas entre os fixos: [cursor, limite), preenchidas de baixo para cima
        gaps: list[list[int]] = []
        cursor = self._start
        for segment in fixed:
            gaps.append([cursor, segment.base])
            cursor = segment.end
        gaps.append([cursor, self._start + self._size])

        placed = list(fixed)
        moves: list[Move] = []
        for segment in self._segments:
            if segment.fixed:
                continue
            gap = next(g for g in gaps if g[1] - g[0] >= segment.size)
            base, gap[0] = gap[0], gap[0] + segment.size
            if base != segment.base:
                moves.append(
                    Move(segment.id, segment.name, segment.base, base, segment.size)
                )
            placed.append(replace(segment, base=base))
        self._segments = sorted(placed, key=lambda s: s.base)
        return tuple(moves)

    def _validate_name(self, name: str) -> None:
        if not name or len(name) > MAX_NAME_LENGTH or not name.isprintable():
            raise InvalidArgument(
                f"nome de segmento inválido: {name!r} (1 a {MAX_NAME_LENGTH} "
                "caracteres visíveis)"
            )
        if any(segment.name == name for segment in self._segments):
            raise InvalidArgument(f"já existe um segmento chamado {name!r}")
