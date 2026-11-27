import pytest

from simulador_so.app import Simulator
from simulador_so.domain.errors import NotDirectory, NotFound


def test_session_starts_at_root(simulator: Simulator) -> None:
    assert simulator.session.cwd is simulator.filesystem.root
    assert simulator.session.cwd_path == "/"


def test_change_directory_absolute_and_relative(simulator: Simulator) -> None:
    simulator.filesystem.mkdir("/a/b", parents=True)
    session = simulator.session

    assert session.change_directory("/a").path == "/a"
    assert session.change_directory("b").path == "/a/b"
    assert session.change_directory("..").path == "/a"
    assert session.change_directory(".").path == "/a"
    assert session.change_directory("../../..").path == "/"


def test_failed_change_directory_keeps_cwd(simulator: Simulator) -> None:
    filesystem, session = simulator.filesystem, simulator.session
    filesystem.mkdir("/a")
    filesystem.create("/a/arquivo", 1)
    session.change_directory("/a")

    with pytest.raises(NotFound):
        session.change_directory("inexistente")
    with pytest.raises(NotDirectory):
        session.change_directory("arquivo")
    assert session.cwd_path == "/a"
