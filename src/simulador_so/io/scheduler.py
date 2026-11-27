"""Algoritmos de escalonamento da cabeça do disco (HDD).

Funções puras: recebem as requisições pendentes, a posição e o sentido da
cabeça e o número de trilhas, e devolvem a ordem de atendimento com cada
movimento. Nada aqui altera estado.

Convenções:

- **FCFS:** ordem de chegada (instante e, depois, número da requisição).
- **SSTF:** a requisição de menor distância à cabeça; em empate, a de menor
  trilha e, depois, a que chegou antes.
- **SCAN (elevador):** atende tudo no sentido atual, em ordem de trilha. Se
  ainda restarem requisições do outro lado, vai **até a borda do disco**
  (trilha 0 ou a última) e inverte o sentido. Se não restar nada, para na
  última requisição atendida. A ida até a borda conta no deslocamento e
  aparece como movimento "até o limite".
- **C-SCAN (circular):** atende só no sentido atual. Se restarem
  requisições, vai até a borda, **volta à borda oposta** e continua no mesmo
  sentido. A ida até a borda e o retorno contam no deslocamento total; o
  relatório mostra quanto foi retorno.
- Requisições na trilha em que a cabeça já está são atendidas sem
  deslocamento.
"""

from collections.abc import Callable, Sequence

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)
from simulador_so.io.models import (
    Direction,
    DiskRequest,
    MoveKind,
    Movement,
    ScheduleResult,
    SchedulingAlgorithm,
)


def schedule(
    algorithm: SchedulingAlgorithm,
    requests: Sequence[DiskRequest],
    *,
    head: int,
    direction: Direction,
    tracks: int,
) -> ScheduleResult:
    """Atende todas as ``requests`` com o algoritmo pedido."""
    require_positive_int(tracks, "número de trilhas")
    require_non_negative_int(head, "posição da cabeça")
    if head >= tracks:
        raise InvalidArgument(f"cabeça na trilha {head}, mas o disco tem {tracks}")
    for request in requests:
        if not 0 <= request.track < tracks:
            raise InvalidArgument(
                f"requisição {request.id} na trilha {request.track}, fora do disco "
                f"(0 a {tracks - 1})"
            )
    planner = _PLANNERS[algorithm]
    movements, final_direction = planner(list(requests), head, direction, tracks)
    served = tuple(m.request for m in movements if m.request is not None)
    return ScheduleResult(
        algorithm=algorithm,
        start_head=head,
        start_direction=direction,
        final_head=movements[-1].end if movements else head,
        final_direction=final_direction,
        served=served,
        movements=tuple(movements),
    )


Plan = tuple[list[Movement], Direction]


def _arrival(request: DiskRequest) -> tuple[int, int]:
    return (request.arrival_time, request.id)


def _serve(head: int, request: DiskRequest) -> Movement:
    return Movement(head, request.track, MoveKind.SERVICE, request)


def _fcfs(
    requests: list[DiskRequest], head: int, direction: Direction, tracks: int
) -> Plan:
    movements = []
    for request in sorted(requests, key=_arrival):
        movements.append(_serve(head, request))
        head = request.track
    return movements, direction


def _sstf(
    requests: list[DiskRequest], head: int, direction: Direction, tracks: int
) -> Plan:
    pending = list(requests)
    movements = []
    while pending:
        current = head
        chosen = min(
            pending,
            key=lambda r: (abs(r.track - current), r.track, *_arrival(r)),
        )
        pending.remove(chosen)
        movements.append(_serve(head, chosen))
        head = chosen.track
    return movements, direction


def _sweep(
    requests: list[DiskRequest], head: int, direction: Direction
) -> tuple[list[DiskRequest], list[DiskRequest]]:
    """Divide as requisições em (à frente no sentido atual, atrás), cada grupo
    ordenado na ordem em que a cabeça as encontraria."""

    def key(r: DiskRequest) -> tuple[int, int, int]:
        return (r.track, *_arrival(r))

    if direction is Direction.UP:
        ahead = sorted((r for r in requests if r.track >= head), key=key)
        behind = [r for r in requests if r.track < head]
    else:
        ahead = sorted(
            (r for r in requests if r.track <= head),
            key=lambda r: (-r.track, *_arrival(r)),
        )
        behind = [r for r in requests if r.track > head]
    return ahead, behind


def _edge(direction: Direction, tracks: int) -> int:
    return tracks - 1 if direction is Direction.UP else 0


def _scan(
    requests: list[DiskRequest], head: int, direction: Direction, tracks: int
) -> Plan:
    movements: list[Movement] = []
    ahead, behind = _sweep(requests, head, direction)
    for request in ahead:
        movements.append(_serve(head, request))
        head = request.track
    if not behind:
        return movements, direction
    edge = _edge(direction, tracks)
    if head != edge:
        movements.append(Movement(head, edge, MoveKind.LIMIT))
        head = edge
    reverse = direction.opposite
    back, _ = _sweep(behind, head, reverse)
    for request in back:
        movements.append(_serve(head, request))
        head = request.track
    return movements, reverse


def _cscan(
    requests: list[DiskRequest], head: int, direction: Direction, tracks: int
) -> Plan:
    movements: list[Movement] = []
    ahead, behind = _sweep(requests, head, direction)
    for request in ahead:
        movements.append(_serve(head, request))
        head = request.track
    if not behind:
        return movements, direction
    edge = _edge(direction, tracks)
    if head != edge:
        movements.append(Movement(head, edge, MoveKind.LIMIT))
    opposite_edge = _edge(direction.opposite, tracks)
    movements.append(Movement(edge, opposite_edge, MoveKind.RETURN))
    head = opposite_edge
    rest, _ = _sweep(behind, head, direction)
    for request in rest:
        movements.append(_serve(head, request))
        head = request.track
    return movements, direction


_PLANNERS: dict[
    SchedulingAlgorithm,
    Callable[[list[DiskRequest], int, Direction, int], Plan],
] = {
    SchedulingAlgorithm.FCFS: _fcfs,
    SchedulingAlgorithm.SSTF: _sstf,
    SchedulingAlgorithm.SCAN: _scan,
    SchedulingAlgorithm.CSCAN: _cscan,
}
