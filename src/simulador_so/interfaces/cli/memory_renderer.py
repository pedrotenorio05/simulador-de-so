"""Apresentação da memória (etapa 4)."""

from simulador_so.domain.units import format_bytes
from simulador_so.interfaces.cli.fs_renderer import percent, plural, render_size
from simulador_so.memory.paging import (
    AccessResult,
    Counters,
    FrameInfo,
    ReplacementPolicy,
    SpaceInfo,
    Translation,
)
from simulador_so.memory.reserved import Interval, Move, RegionReport, Segment
from simulador_so.memory.service import MemoryFragmentation, MemoryLayout


def address(value: int) -> str:
    return f"0x{value:05X}"


def span(start: int, end: int) -> str:
    """Intervalo semiaberto ``[start, end)`` como endereços inclusivos."""
    return f"{address(start)}–{address(end - 1)}"


def render_layout(layout: MemoryLayout) -> list[str]:
    frames = layout.frames_end - layout.frames_start
    last_frame = layout.first_frame + layout.frame_count - 1
    lines = [
        f"RAM: {render_size(layout.ram_size)}",
        f"  região reservada: {span(layout.reserved_start, layout.reserved_end)}, "
        f"{format_bytes(layout.reserved_end - layout.reserved_start)}, contígua",
        f"  região dinâmica:  {span(layout.frames_start, layout.frames_end)}, "
        f"{format_bytes(frames)}: molduras {layout.first_frame} a {last_frame} "
        f"({layout.frame_count} × {format_bytes(layout.page_size)})",
    ]
    if layout.unused:
        lines.append(f"  fora das regiões: {format_bytes(layout.unused)}")
    return lines


def _segment_kind(segment: Segment) -> str:
    if segment.protected:
        return "fixo, protegido"
    return "fixo" if segment.fixed else "realocável"


def render_segment(segment: Segment) -> str:
    return (
        f"{segment.name} (#{segment.id}): {span(segment.base, segment.end)}, "
        f"{render_size(segment.size)}, {_segment_kind(segment)}"
    )


def render_free(interval: Interval) -> str:
    return f"livre: {span(interval.start, interval.end)}, {render_size(interval.size)}"


def render_region(report: RegionReport) -> list[str]:
    entries: list[tuple[int, str]] = [
        (s.base, render_segment(s)) for s in report.segments
    ] + [(i.start, render_free(i)) for i in report.free]
    lines = [
        f"região reservada ({report.fit.value}): {span(report.start, report.end)}, "
        f"{render_size(report.size)}",
        *(f"  {text}" for _, text in sorted(entries)),
        f"ocupado: {render_size(report.used)} ({percent(report.used, report.size)}) "
        f"em {plural(len(report.segments), 'segmento', 'segmentos')}",
        f"livre: {render_size(report.total_free)} em "
        f"{plural(len(report.free), 'intervalo', 'intervalos')}; maior intervalo "
        f"livre: {render_size(report.largest_free)}",
        "fragmentação externa: "
        + (
            f"{percent(report.total_free - report.largest_free, report.total_free)} "
            "do espaço livre fica fora do maior intervalo"
            if report.total_free
            else "nenhuma (sem espaço livre)"
        ),
    ]
    return lines


def render_moves(moves: tuple[Move, ...]) -> list[str]:
    if not moves:
        return ["compactação: nada a mover (o espaço livre já está junto)"]
    total = sum(move.size for move in moves)
    return [
        f"compactação: {plural(len(moves), 'segmento movido', 'segmentos movidos')} "
        f"({render_size(total)} copiados)",
        *(
            f"  {m.name} (#{m.segment_id}): {address(m.old_base)} → "
            f"{address(m.new_base)} ({render_size(m.size)})"
            for m in moves
        ),
    ]


# --- paginação ----------------------------------------------------------------------


def render_space_created(info: SpaceInfo) -> list[str]:
    return [
        f"espaço de endereçamento do processo {info.pid}: {render_size(info.size)} "
        f"→ {plural(info.page_count, 'página', 'páginas')} de "
        f"{format_bytes(info.page_size)} (0 a {info.page_count - 1})",
        f"  fragmentação interna: {render_size(info.internal_fragmentation)} sem uso "
        "na última página",
        "  nenhuma página residente ainda (paginação sob demanda)",
    ]


def render_translation(t: Translation, page_size: int) -> list[str]:
    return [
        f"processo {t.pid}, endereço lógico {t.address} ({address(t.address)}):",
        f"  página = {t.address} // {page_size} = {t.page}; "
        f"deslocamento = {t.address} % {page_size} = {t.offset}",
        f"  página {t.page} → moldura {t.frame}",
        f"  endereço físico = {t.frame} × {page_size} + {t.offset} = {t.physical} "
        f"({address(t.physical)})",
    ]


def describe_access(result: AccessResult) -> str:
    t = result.translation
    kind = "escrita" if result.write else "leitura"
    head = f"PID {t.pid}, página {t.page}, {kind}"
    if not result.fault:
        return f"{head}: acerto na moldura {t.frame} (físico {address(t.physical)})"
    parts = [f"{head}: PAGE FAULT → moldura {t.frame}"]
    eviction = result.eviction
    if eviction is None:
        parts.append("moldura livre")
    else:
        victim = f"vítima: PID {eviction.pid}, página {eviction.page}"
        if eviction.saved_to_swap:
            victim += f" (modificada: gravada no swap, slot {eviction.swap_slot})"
        elif eviction.swap_slot is not None:
            victim += f" (limpa: a cópia do slot {eviction.swap_slot} vale)"
        else:
            victim += " (limpa e nunca gravada: descartada)"
        parts.append(victim)
    if result.loaded_from_swap is not None:
        parts.append(f"carregada do swap, slot {result.loaded_from_swap}")
    else:
        parts.append("primeiro acesso: página zerada")
    return "; ".join(parts)


def render_page_table(info: SpaceInfo) -> list[str]:
    lines = [
        f"tabela de páginas do processo {info.pid} ({render_size(info.size)}, "
        f"{plural(info.page_count, 'página', 'páginas')}; "
        f"{info.resident} residente(s)):",
        "  página  moldura  M  R  último uso  swap  versão",
    ]
    for page in info.pages:
        frame = str(page.frame) if page.present else "—"
        slot = "—" if page.swap_slot is None else str(page.swap_slot)
        lines.append(
            f"  {page.page:>6}  {frame:>7}  {'1' if page.dirty else '0'}  "
            f"{'1' if page.referenced else '0'}  {page.last_use:>10}  {slot:>4}  "
            f"{page.version:>6}"
        )
    lines.append(
        "  M = modificada (dirty); R = referenciada; versão sobe a cada escrita"
    )
    return lines


def render_frames(
    frames: tuple[FrameInfo, ...], policy: ReplacementPolicy
) -> list[str]:
    used = sum(1 for f in frames if f.pid is not None)
    lines = [
        f"molduras ({policy.value}): {used} de {len(frames)} ocupadas",
        "  moldura  conteúdo              M  R  último uso",
    ]
    for frame in frames:
        if frame.pid is None:
            lines.append(f"  {frame.frame:>7}  livre")
            continue
        content = f"PID {frame.pid}, página {frame.page}"
        lines.append(
            f"  {frame.frame:>7}  {content:<20}  {'1' if frame.dirty else '0'}  "
            f"{'1' if frame.referenced else '0'}  {frame.last_use:>10}"
        )
    return lines


def render_counters(label: str, c: Counters) -> str:
    rate = f" ({percent(c.faults, c.accesses)})" if c.accesses else ""
    return (
        f"{label}: acessos {c.accesses}; acertos {c.hits}; page faults "
        f"{c.faults}{rate}; remoções {c.evictions}; page-outs {c.page_outs}; "
        f"page-ins {c.page_ins}"
    )


def render_fragmentation(frag: MemoryFragmentation, page_size: int) -> list[str]:
    lines = ["fragmentação interna (região paginada):"]
    if not frag.processes:
        lines.append("  nenhum processo com espaço de endereçamento")
    for pid, size, pages, waste in frag.processes:
        lines.append(
            f"  PID {pid}: {render_size(size)} em "
            f"{plural(pages, 'página', 'páginas')} de {format_bytes(page_size)} → "
            f"{render_size(waste)} sem uso"
        )
    lines.append(f"  total: {render_size(frag.internal_total)}")
    reserved = frag.reserved
    outside = reserved.total_free - reserved.largest_free
    lines.append(
        "fragmentação externa: não se aplica às molduras (todas do mesmo "
        "tamanho); na região reservada, "
        + (
            f"{percent(outside, reserved.total_free)} do espaço livre fica fora "
            "do maior intervalo"
            if reserved.total_free
            else "não há espaço livre"
        )
    )
    return lines
