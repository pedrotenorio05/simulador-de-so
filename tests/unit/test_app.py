import dataclasses
import random

import pytest

from simulador_so.app import build_simulator
from simulador_so.config import DEFAULT_SEED, SimulatorConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import ConfigurationError


def test_default_config_uses_default_seed() -> None:
    assert SimulatorConfig().seed == DEFAULT_SEED


@pytest.mark.parametrize("bad", [-1, 1.0, "42", True])
def test_config_rejects_invalid_seed(bad: object) -> None:
    with pytest.raises(ConfigurationError):
        SimulatorConfig(seed=bad)  # type: ignore[arg-type]


def test_config_is_immutable() -> None:
    config = SimulatorConfig(seed=1)
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.seed = 2  # type: ignore[misc]


def test_simulator_starts_from_known_state() -> None:
    simulator = build_simulator()
    assert simulator.config == SimulatorConfig()
    assert simulator.clock.now == 0
    assert len(simulator.events) == 0


def test_same_seed_produces_same_random_sequence() -> None:
    first = build_simulator(SimulatorConfig(seed=7))
    second = build_simulator(SimulatorConfig(seed=7))
    assert [first.rng.random() for _ in range(5)] == [
        second.rng.random() for _ in range(5)
    ]


def test_different_seeds_produce_different_sequences() -> None:
    first = build_simulator(SimulatorConfig(seed=1))
    second = build_simulator(SimulatorConfig(seed=2))
    assert [first.rng.random() for _ in range(5)] != [
        second.rng.random() for _ in range(5)
    ]


def test_clock_and_rng_are_injectable() -> None:
    clock = SimulationClock(start=50)
    rng = random.Random(0)
    simulator = build_simulator(clock=clock, rng=rng)

    assert simulator.clock is clock
    assert simulator.rng is rng
    assert simulator.events.publish("test", "tick").time == 50
