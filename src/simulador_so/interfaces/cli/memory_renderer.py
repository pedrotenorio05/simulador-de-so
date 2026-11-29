"""Apresentação da memória (etapa 4)."""

from simulador_so.domain.units import format_bytes
from simulador_so.interfaces.cli.fs_renderer import percent, plural, render_size
from simulador_so.memory.reserved import Interval, Move, RegionReport, Segment
from simulador_so.memory.service import MemoryLayout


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
