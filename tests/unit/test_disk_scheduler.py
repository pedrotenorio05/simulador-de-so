"""Escalonadores de disco, conferidos com exemplos calculados à mão.

Fila clássica de livro-texto (Silberschatz), disco de 200 trilhas, cabeça na
trilha 53: 98, 183, 37, 122, 14, 124, 65, 67.
"""

import pytest

from simulador_so.domain.errors import InvalidArgument
from simulador_so.io.disk import HardDisk, track_of_block
from simulador_so.io.models import (
    Direction,
    DiskRequest,
    MoveKind,
    Operation,
    ScheduleResult,
    SchedulingAlgorithm,
)
from simulador_so.io.scheduler import schedule

TRACKS = 200
GUIDE_QUEUE = [98, 183, 37, 122, 14]
TEXTBOOK_QUEUE = [98, 183, 37, 122, 14, 124, 65, 67]


def requests(
    tracks: list[int], *, arrivals: list[int] | None = None
) -> list[DiskRequest]:
    times = arrivals or [0] * len(tracks)
    return [
        DiskRequest(
            id=i + 1,
            operation=Operation.READ,
            track=track,
            size=4096,
            origin="teste",
            arrival_time=time,
        )
        for i, (track, time) in enumerate(zip(tracks, times, strict=True))
    ]


def run(
    algorithm: SchedulingAlgorithm,
    tracks: list[int],
    *,
    head: int = 53,
    direction: Direction = Direction.UP,
) -> ScheduleResult:
    return schedule(
        algorithm, requests(tracks), head=head, direction=direction, tracks=TRACKS
    )


# --- Testes de aceitação da etapa 2 -----------------------------------------


def test_item2_sstf_guide_example_totals_208() -> None:
    result = run(SchedulingAlgorithm.SSTF, GUIDE_QUEUE)
    assert result.path == (53, 37, 14, 98, 122, 183)
    assert [m.distance for m in result.movements] == [16, 23, 84, 24, 61]
    assert result.total_distance == 208


def test_item3_fcfs_keeps_arrival_order() -> None:
    result = run(SchedulingAlgorithm.FCFS, GUIDE_QUEUE)
    assert result.path == (53, 98, 183, 37, 122, 14)
    assert result.total_distance == 45 + 85 + 146 + 85 + 108


def test_fcfs_uses_arrival_time_then_request_number() -> None:
    batch = requests([10, 20, 30], arrivals=[5, 0, 5])
    result = schedule(
        SchedulingAlgorithm.FCFS, batch, head=0, direction=Direction.UP, tracks=TRACKS
    )
    assert [r.track for r in result.served] == [20, 10, 30]


# --- Exemplos de livro-texto ----------------------------------------------------


def test_textbook_fcfs_640() -> None:
    assert run(SchedulingAlgorithm.FCFS, TEXTBOOK_QUEUE).total_distance == 640


def test_textbook_sstf_236() -> None:
    result = run(SchedulingAlgorithm.SSTF, TEXTBOOK_QUEUE)
    assert result.path == (53, 65, 67, 37, 14, 98, 122, 124, 183)
    assert result.total_distance == 236


def test_textbook_scan_towards_zero_236() -> None:
    result = run(SchedulingAlgorithm.SCAN, TEXTBOOK_QUEUE, direction=Direction.DOWN)
    assert result.path == (53, 37, 14, 0, 65, 67, 98, 122, 124, 183)
    assert result.total_distance == 236
    assert result.limit_distance == 14  # 14 → 0
    assert result.final_direction is Direction.UP


def test_textbook_cscan_upwards_counts_the_return() -> None:
    result = run(SchedulingAlgorithm.CSCAN, TEXTBOOK_QUEUE)
    assert result.path == (53, 65, 67, 98, 122, 124, 183, 199, 0, 14, 37)
    kinds = [m.kind for m in result.movements]
    assert kinds.count(MoveKind.LIMIT) == 1 and kinds.count(MoveKind.RETURN) == 1
    assert result.limit_distance == 16  # 183 → 199
    assert result.return_distance == 199  # 199 → 0
    assert result.total_distance == 382  # 183 sem o retorno
    assert result.final_direction is Direction.UP


# --- Itens 4: SCAN e C-SCAN respeitam limites e sentido ------------------------


def test_scan_upwards_goes_to_last_track_before_reversing() -> None:
    result = run(SchedulingAlgorithm.SCAN, GUIDE_QUEUE)
    assert result.path == (53, 98, 122, 183, 199, 37, 14)
    assert result.limit_distance == 16
    assert result.total_distance == (199 - 53) + (199 - 14)


def test_scan_stops_at_last_request_when_nothing_is_behind() -> None:
    result = run(SchedulingAlgorithm.SCAN, [60, 90], direction=Direction.UP)
    assert result.path == (53, 60, 90)
    assert result.limit_distance == 0
    assert result.final_direction is Direction.UP


def test_scan_reverses_immediately_if_head_is_at_the_edge() -> None:
    result = run(SchedulingAlgorithm.SCAN, [10, 150], head=199)
    assert result.path == (199, 150, 10)
    assert result.limit_distance == 0


def test_scan_with_everything_behind_still_goes_to_the_edge() -> None:
    result = run(SchedulingAlgorithm.SCAN, [10, 20], direction=Direction.UP)
    assert result.path == (53, 199, 20, 10)


def test_cscan_downwards_mirrors_the_upward_case() -> None:
    result = run(SchedulingAlgorithm.CSCAN, GUIDE_QUEUE, direction=Direction.DOWN)
    assert result.path == (53, 37, 14, 0, 199, 183, 122, 98)
    assert result.return_distance == 199
    assert result.final_direction is Direction.DOWN


def test_cscan_without_requests_behind_has_no_return() -> None:
    result = run(SchedulingAlgorithm.CSCAN, [60, 199])
    assert result.path == (53, 60, 199)
    assert result.return_distance == 0


def test_cscan_last_request_on_the_edge_skips_the_limit_move() -> None:
    result = run(SchedulingAlgorithm.CSCAN, [199, 10])
    assert result.path == (53, 199, 0, 10)
    assert result.limit_distance == 0


# --- casos-limite ------------------------------------------------------------------


@pytest.mark.parametrize("algorithm", list(SchedulingAlgorithm))
def test_empty_queue_does_not_move(algorithm: SchedulingAlgorithm) -> None:
    result = run(algorithm, [])
    assert (result.served, result.movements, result.final_head) == ((), (), 53)
    assert result.average_distance == 0


@pytest.mark.parametrize("algorithm", list(SchedulingAlgorithm))
def test_request_on_current_track_costs_nothing(algorithm: SchedulingAlgorithm) -> None:
    result = run(algorithm, [53])
    assert result.total_distance == 0
    assert len(result.served) == 1


@pytest.mark.parametrize("algorithm", list(SchedulingAlgorithm))
def test_every_request_is_served_exactly_once(algorithm: SchedulingAlgorithm) -> None:
    batch = requests([5, 199, 0, 53, 53, 120, 7, 7])
    result = schedule(algorithm, batch, head=53, direction=Direction.UP, tracks=TRACKS)
    assert sorted(r.id for r in result.served) == [r.id for r in batch]


def test_sstf_tie_prefers_lower_track_then_earlier_arrival() -> None:
    result = run(SchedulingAlgorithm.SSTF, [63, 43, 43])  # 43 e 63 a 10 trilhas
    assert [r.id for r in result.served] == [2, 3, 1]


def test_average_distance_per_request() -> None:
    result = run(SchedulingAlgorithm.SSTF, GUIDE_QUEUE)
    assert result.average_distance == pytest.approx(208 / 5)


def test_rejects_requests_outside_the_disk() -> None:
    with pytest.raises(InvalidArgument, match="fora do disco"):
        run(SchedulingAlgorithm.FCFS, [200])
    with pytest.raises(InvalidArgument):
        run(SchedulingAlgorithm.FCFS, [10], head=200)


@pytest.mark.parametrize(
    ("text", "algorithm"),
    [
        ("fcfs", SchedulingAlgorithm.FCFS),
        ("SSTF", SchedulingAlgorithm.SSTF),
        ("scan", SchedulingAlgorithm.SCAN),
        ("c-scan", SchedulingAlgorithm.CSCAN),
        ("cscan", SchedulingAlgorithm.CSCAN),
    ],
)
def test_algorithm_parsing(text: str, algorithm: SchedulingAlgorithm) -> None:
    assert SchedulingAlgorithm.parse(text) is algorithm


def test_unknown_algorithm_and_direction() -> None:
    with pytest.raises(InvalidArgument, match="opções: fcfs, sstf, scan, cscan"):
        SchedulingAlgorithm.parse("look")
    with pytest.raises(InvalidArgument):
        Direction.parse("lado")


# --- geometria --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("block", "expected"), [(0, 0), (5, 0), (6, 1), (512, 100), (1023, 199)]
)
def test_block_to_track_mapping(block: int, expected: int) -> None:
    assert track_of_block(block, total_blocks=1024, tracks=200) == expected


def test_block_mapping_rejects_blocks_outside_the_disk() -> None:
    with pytest.raises(InvalidArgument):
        track_of_block(1024, total_blocks=1024, tracks=200)


def test_hard_disk_head_positioning() -> None:
    disk = HardDisk(tracks=200, head=53)
    assert (disk.head, disk.direction) == (53, Direction.UP)
    disk.position_head(10, Direction.DOWN)
    assert (disk.head, disk.direction) == (10, Direction.DOWN)
    with pytest.raises(InvalidArgument):
        disk.position_head(200)
    assert disk.head == 10
