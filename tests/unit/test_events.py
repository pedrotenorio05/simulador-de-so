import pytest

from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.events import Event, EventBus


@pytest.fixture
def clock() -> SimulationClock:
    return SimulationClock()


@pytest.fixture
def bus(clock: SimulationClock) -> EventBus:
    return EventBus(clock)


def test_publish_records_event_with_sequence_and_logical_time(
    bus: EventBus, clock: SimulationClock
) -> None:
    first = bus.publish("fs", "file_created", path="/a")
    clock.advance(7)
    second = bus.publish("io", "request_submitted", block=3)

    assert (first.sequence, first.time, first.name) == (1, 0, "fs/file_created")
    assert (second.sequence, second.time, second.name) == (2, 7, "io/request_submitted")
    assert first.data == {"path": "/a"}
    assert bus.history == (first, second)
    assert len(bus) == 2


def test_event_data_is_read_only(bus: EventBus) -> None:
    event = bus.publish("fs", "file_created", path="/a")
    with pytest.raises(TypeError):
        event.data["path"] = "/b"  # type: ignore[index]


def test_event_data_is_a_snapshot(bus: EventBus) -> None:
    payload = {"path": "/a"}
    event = bus.publish("fs", "file_created", **payload)
    payload["path"] = "/b"
    assert event.data["path"] == "/a"


def test_subscribers_receive_events_in_order(bus: EventBus) -> None:
    received: list[Event] = []
    bus.subscribe(received.append)

    bus.publish("fs", "a")
    bus.publish("fs", "b")

    assert [event.kind for event in received] == ["a", "b"]


def test_unsubscribe_stops_delivery(bus: EventBus) -> None:
    received: list[Event] = []
    unsubscribe = bus.subscribe(received.append)

    bus.publish("fs", "a")
    unsubscribe()
    unsubscribe()  # idempotente
    bus.publish("fs", "b")

    assert [event.kind for event in received] == ["a"]
    assert len(bus) == 2  # o histórico continua registrando tudo


def test_history_cannot_be_mutated_from_outside(bus: EventBus) -> None:
    bus.publish("fs", "a")
    history = bus.history
    assert isinstance(history, tuple)
    assert len(bus.history) == 1
