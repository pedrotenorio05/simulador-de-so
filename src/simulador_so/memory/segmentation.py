"""Segmentação: tabela de segmentos com base e limite (processos críticos).

Um processo crítico não é paginado: cada parte lógica dele (código, dados,
pilha) é um **segmento** contíguo na região reservada. O endereço lógico é o
par ``(segmento, deslocamento)``, e a tradução usa a **tabela de segmentos**
do dono:

- o número (ou o nome) escolhe a entrada da tabela;
- se ``deslocamento ≥ limite``, é uma **violação de segmento** (o famoso
  *segmentation fault*): o acesso é recusado e nada é lido;
- escrever num segmento somente leitura (``ro``, como o de código) também é
  recusado;
- senão, ``endereço físico = base + deslocamento``.

A tabela guarda o **id** do segmento da região, não o endereço. A base é
lida na hora da tradução, então a compactação (que só muda bases) não
invalida nada: é o mesmo papel do registrador de base no hardware.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from simulador_so.domain.errors import InvalidArgument, MemoryFault, SegmentNotFound
from simulador_so.domain.validation import require_non_negative_int
from simulador_so.memory.reserved import ReservedRegion, Segment

MAX_SEGMENTS = 8


class SegmentationFault(MemoryFault):
    """Acesso fora do limite, a um segmento inexistente ou escrita proibida."""

    code = "violacao_de_segmento"


@dataclass(frozen=True, slots=True)
class SegmentSpec:
    name: str
    size: int
    read_only: bool = False


@dataclass(frozen=True, slots=True)
class SegmentEntry:
    """Linha da tabela: número, nome, base atual, limite e proteção."""

    number: int
    name: str
    region_name: str
    base: int
    limit: int
    read_only: bool

    @property
    def end(self) -> int:
        return self.base + self.limit


@dataclass(frozen=True, slots=True)
class SegmentTranslation:
    owner: str
    entry: SegmentEntry
    offset: int
    write: bool

    @property
    def physical(self) -> int:
        return self.entry.base + self.offset


@dataclass(slots=True)
class _Row:
    name: str
    region_id: int
    read_only: bool


class SegmentTables:
    """Tabelas de segmentos por dono, apoiadas na região reservada."""

    def __init__(
        self, region: ReservedRegion, publish: Callable[..., None] | None = None
    ) -> None:
        self._region = region
        self._tables: dict[str, list[_Row]] = {}
        self._publish = publish or (lambda kind, **data: None)

    def owners(self) -> tuple[str, ...]:
        return tuple(sorted(self._tables))

    def owner_of(self, region_name: str) -> str | None:
        """Dono da tabela que contém o segmento ``region_name`` da região."""
        try:
            region_id = self._region.segment(region_name).id
        except SegmentNotFound:
            return None
        for owner, rows in self._tables.items():
            if any(row.region_id == region_id for row in rows):
                return owner
        return None

    def create(
        self,
        owner: str,
        specs: Sequence[SegmentSpec],
        *,
        region_names: Sequence[str] | None = None,
    ) -> tuple[SegmentEntry, ...]:
        """Aloca cada segmento na região e monta a tabela; tudo ou nada."""
        if not owner or not owner.isprintable() or ":" in owner:
            raise InvalidArgument(f"dono inválido: {owner!r}")
        if owner in self._tables:
            raise InvalidArgument(f"{owner} já tem uma tabela de segmentos")
        if not 1 <= len(specs) <= MAX_SEGMENTS:
            raise InvalidArgument(f"informe de 1 a {MAX_SEGMENTS} segmentos")
        names = [spec.name for spec in specs]
        if len(set(names)) != len(names):
            raise InvalidArgument("nomes de segmento repetidos na tabela")
        for name in names:
            if not name or not name.isprintable() or ":" in name or name.isdigit():
                raise InvalidArgument(f"nome de segmento inválido: {name!r}")
        targets = list(region_names or (f"{owner}:{name}" for name in names))
        rows: list[_Row] = []
        try:
            for spec, target in zip(specs, targets, strict=True):
                segment = self._region.allocate(target, spec.size)
                rows.append(_Row(spec.name, segment.id, spec.read_only))
        except Exception:
            for row in rows:
                self._region.release(self._region_segment(row).name)
            raise
        self._tables[owner] = rows
        table = self.table(owner)
        self._publish(
            "segment_table_created",
            owner=owner,
            segments=tuple((e.name, e.base, e.limit) for e in table),
        )
        return table

    def destroy(self, owner: str) -> tuple[SegmentEntry, ...]:
        table = self.table(owner)
        for entry in table:
            self._region.release(entry.region_name)
        del self._tables[owner]
        self._publish("segment_table_destroyed", owner=owner, segments=len(table))
        return table

    def table(self, owner: str) -> tuple[SegmentEntry, ...]:
        rows = self._tables.get(owner)
        if rows is None:
            raise SegmentNotFound(f"{owner} não tem tabela de segmentos")
        entries = []
        for number, row in enumerate(rows):
            segment = self._region_segment(row)
            entries.append(
                SegmentEntry(
                    number,
                    row.name,
                    segment.name,
                    segment.base,
                    segment.size,
                    row.read_only,
                )
            )
        return tuple(entries)

    def translate(
        self, owner: str, segment: str, offset: int, *, write: bool = False
    ) -> SegmentTranslation:
        """``(segmento, deslocamento)`` → endereço físico, com proteção."""
        require_non_negative_int(offset, "deslocamento")
        table = self.table(owner)
        entry = next(
            (
                e
                for e in table
                if e.name == segment or (segment.isdigit() and e.number == int(segment))
            ),
            None,
        )
        if entry is None:
            self._fault(owner, segment, offset, "inexistente")
            raise SegmentationFault(
                f"violação de segmento: {owner} não tem o segmento {segment!r} "
                f"(a tabela tem {len(table)}: 0 a {len(table) - 1})"
            )
        if offset >= entry.limit:
            self._fault(owner, entry.name, offset, "fora do limite")
            raise SegmentationFault(
                f"violação de segmento: deslocamento {offset} ≥ limite {entry.limit} "
                f"do segmento {entry.number} ({entry.name}) de {owner}; acesso recusado"
            )
        if write and entry.read_only:
            self._fault(owner, entry.name, offset, "escrita em somente leitura")
            raise SegmentationFault(
                f"violação de proteção: o segmento {entry.number} ({entry.name}) de "
                f"{owner} é somente leitura"
            )
        return SegmentTranslation(owner, entry, offset, write)

    def check(self) -> None:
        """Toda linha aponta para um segmento existente, sem compartilhar."""
        seen: set[int] = set()
        for rows in self._tables.values():
            for row in rows:
                self._region_segment(row)
                assert row.region_id not in seen, "segmento em duas tabelas"
                seen.add(row.region_id)

    def _region_segment(self, row: _Row) -> Segment:
        segment = next(
            (s for s in self._region.segments if s.id == row.region_id), None
        )
        assert segment is not None, f"segmento {row.name} sumiu da região"
        return segment

    def _fault(self, owner: str, segment: str, offset: int, reason: str) -> None:
        self._publish(
            "segmentation_fault",
            owner=owner,
            segment=segment,
            offset=offset,
            reason=reason,
        )
