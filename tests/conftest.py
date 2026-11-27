import io

import pytest

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import SimulatorConfig
from simulador_so.interfaces.cli.catalog import build_registry
from simulador_so.interfaces.cli.shell import Shell


@pytest.fixture
def simulator() -> Simulator:
    return build_simulator(SimulatorConfig(seed=42))


@pytest.fixture
def output() -> io.StringIO:
    return io.StringIO()


@pytest.fixture
def shell(simulator: Simulator, output: io.StringIO) -> Shell:
    return Shell(simulator, build_registry(), output)
