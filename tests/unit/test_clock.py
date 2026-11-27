import pytest

from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import InvalidArgument


def test_clock_starts_at_zero_by_default() -> None:
    assert SimulationClock().now == 0


def test_clock_can_start_at_given_instant() -> None:
    assert SimulationClock(start=100).now == 100


def test_advance_accumulates_and_returns_new_instant() -> None:
    clock = SimulationClock()
    assert clock.advance(5) == 5
    assert clock.advance(0) == 5
    assert clock.advance(10) == 15
    assert clock.now == 15


def test_advance_to_moves_forward() -> None:
    clock = SimulationClock(start=3)
    assert clock.advance_to(3) == 3
    assert clock.advance_to(20) == 20


def test_clock_never_goes_back_in_time() -> None:
    clock = SimulationClock(start=10)
    with pytest.raises(InvalidArgument, match="não volta no tempo"):
        clock.advance_to(9)
    assert clock.now == 10  # estado intacto após a falha


@pytest.mark.parametrize("bad", [-1, 1.5, "3", True, None])
def test_advance_rejects_invalid_increments(bad: object) -> None:
    clock = SimulationClock()
    with pytest.raises(InvalidArgument):
        clock.advance(bad)  # type: ignore[arg-type]
    assert clock.now == 0


@pytest.mark.parametrize("bad", [-5, 2.0, False])
def test_clock_rejects_invalid_start(bad: object) -> None:
    with pytest.raises(InvalidArgument):
        SimulationClock(start=bad)  # type: ignore[arg-type]
