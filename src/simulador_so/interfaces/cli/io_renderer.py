"""Apresentação dos resultados de E/S (etapa 2)."""

from simulador_so.io.models import DiskRequest, Movement, ScheduleResult
from simulador_so.io.service import IOStatus


def _average(value: float) -> str:
    return f"{value:.1f}".replace(".", ",")


def _path(result: ScheduleResult) -> str:
    return " → ".join(str(track) for track in result.path)


def describe_request(request: DiskRequest) -> str:
    block = f", bloco {request.block}" if request.block is not None else ""
    return (
        f"#{request.id} {request.operation.value} na trilha {request.track}"
        f"{block} ({request.origin})"
    )


def _movement_label(movement: Movement) -> str:
    if movement.request is not None:
        return describe_request(movement.request)
    return "— " + movement.kind.value


def _breakdown(result: ScheduleResult) -> str:
    parts = []
    if result.limit_distance:
        parts.append(f"{result.limit_distance} até o limite")
    if result.return_distance:
        parts.append(f"{result.return_distance} de retorno")
    return f"; inclui {' e '.join(parts)}" if parts else ""


def render_schedule(result: ScheduleResult) -> list[str]:
    head = (
        f"escalonamento {result.algorithm.value} — cabeça inicial na trilha "
        f"{result.start_head}, sentido {result.start_direction.value}"
    )
    if not result.served:
        return [head, "fila vazia: nenhuma requisição para atender"]
    width = max(len(f"{m.start} → {m.end}") for m in result.movements)
    lines = [head, f"ordem: {_path(result)}", ""]
    lines.append(f"  {'#':>2}  {'movimento'.ljust(width)}  {'trilhas':>7}  requisição")
    for number, movement in enumerate(result.movements, start=1):
        move = f"{movement.start} → {movement.end}"
        lines.append(
            f"  {number:>2}  {move.ljust(width)}  {movement.distance:>7}  "
            f"{_movement_label(movement)}"
        )
    lines += [
        "",
        f"deslocamento total: {result.total_distance} trilhas"
        f"{_breakdown(result)} (média de {_average(result.average_distance)} "
        f"por requisição, {len(result.served)} atendidas)",
        f"cabeça ao final: trilha {result.final_head}, "
        f"sentido {result.final_direction.value}",
    ]
    return lines


def render_comparison(results: list[ScheduleResult]) -> list[str]:
    first = results[0]
    count = len(first.served)
    lines = [
        f"comparação de algoritmos — cabeça na trilha {first.start_head}, "
        f"sentido {first.start_direction.value}, "
        f"{count} {'requisição' if count == 1 else 'requisições'} na fila "
        "(nada é alterado)"
    ]
    if not count:
        lines.append("fila vazia: nada para comparar")
        return lines
    best = min(result.total_distance for result in results)
    width = max(len(result.algorithm.value) for result in results)
    for result in results:
        marker = "  ← menor" if result.total_distance == best else ""
        lines.append(
            f"  {result.algorithm.value.ljust(width)}  "
            f"{result.total_distance:>5} trilhas{_breakdown(result)}{marker}"
        )
        lines.append(f"  {''.ljust(width)}  {_path(result)}")
    return lines


def render_disk_status(status: IOStatus) -> list[str]:
    pending = len(status.pending)
    queue = "requisição pendente" if pending == 1 else "requisições pendentes"
    batches = "lote" if status.batches == 1 else "lotes"
    served = "requisição" if status.served == 1 else "requisições"
    lines = [
        f"HDD simulado: {status.tracks} trilhas (0 a {status.tracks - 1})",
        f"cabeça: trilha {status.head}, sentido {status.direction.value}",
        f"algoritmo padrão: {status.default_algorithm.value}",
        f"mapeamento bloco → trilha: ⌊bloco × {status.tracks} / {status.total_blocks}⌋",
        f"atendimentos: {status.batches} {batches}, {status.served} {served}, "
        f"{status.total_distance} trilhas percorridas",
        f"fila: {pending} {queue}",
    ]
    lines += [f"  {describe_request(request)}" for request in status.pending]
    return lines
