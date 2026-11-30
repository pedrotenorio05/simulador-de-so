"""Integração entre etapas (§9) e invariantes globais (§11.2).

Cada fluxo é verificado pelo estado do subsistema de destino, e não pela
saída de um comando: um comando de alto nível não pode contornar um
subsistema para produzir uma saída convincente.
"""

import io
import random
from pathlib import Path

import pytest

from fs_helpers import snapshot
from invariants import check_simulator
from security_helpers import FAST_SECURITY
from simulador_so.app import Simulator, build_simulator
from simulador_so.config import ProcessConfig, SimulatorConfig
from simulador_so.domain.errors import PermissionDenied, SimulatorError
from simulador_so.domain.units import KIB
from simulador_so.interfaces.cli.shell import EXIT_OK, main
from simulador_so.io.models import Operation
from simulador_so.io.raid import RaidLevel
from simulador_so.processes.models import PageReference, ProcessState, SyncOp, Syscall
from simulador_so.security.integrity import AlertKind

SCENARIO = Path(__file__).parent / "scenarios" / "integracao_completa.txt"


def simulator(seed: int = 42) -> Simulator:
    return build_simulator(
        SimulatorConfig(
            seed=seed, security=FAST_SECURITY, process=ProcessConfig(quantum=2)
        )
    )


# --- §9: um teste por fluxo ------------------------------------------------------


def test_fs_to_io_reads_and_writes_emit_block_requests() -> None:
    sim = simulator()
    sim.filesystem.create("/a", 0)
    info, _ = sim.filesystem.write_file("/a", b"x" * 9000)
    sim.filesystem.read_file("/a")
    blocks = (*info.overhead_blocks, *info.data_blocks)  # índice e dados
    expected = [sim.io.track_of_block(b) for b in blocks]
    requests = [(r.operation, r.track) for r in sim.io.pending]
    assert requests == [(Operation.WRITE, t) for t in expected] + [
        (Operation.READ, t) for t in expected
    ]
    check_simulator(sim)


def test_security_to_fs_authorizes_before_every_operation() -> None:
    sim = simulator()
    sim.security.add_user("ana", "senha-da-ana", home=True)
    sim.filesystem.create("/home/ana/x", 0)
    sim.filesystem.chown("/home/ana/x", sim.security.identity.user("ana").uid)
    sim.security.add_user("beto", "senha-do-beto")
    sim.security.login("beto", "senha-do-beto")
    before, requests = snapshot(sim.filesystem), len(sim.io.pending)
    for operation in (
        lambda: sim.filesystem.tree("/home/ana"),
        lambda: sim.filesystem.read_file("/home/ana/x"),
        lambda: sim.filesystem.read_file("/home/../home/ana/./x"),
        lambda: sim.filesystem.create("/home/ana/y", 1),
        lambda: sim.filesystem.delete("/home/ana/x"),
    ):
        with pytest.raises(PermissionDenied):
            operation()
    assert snapshot(sim.filesystem) == before
    assert len(sim.io.pending) == requests  # negado antes de chegar ao disco
    check_simulator(sim)


def test_security_to_storage_encrypts_before_allocation_and_verifies_bytes() -> None:
    sim = simulator()
    sim.filesystem.create("/s", 0)
    sim.filesystem.write_file("/s", b"segredo industrial")
    sim.filesystem.encrypt_file("/s")
    raw = b"".join(b.data or b"" for b in sim.filesystem.device.blocks())
    assert b"segredo industrial" not in raw
    block = sim.filesystem.stat("/s").data_blocks[0]  # type: ignore[union-attr]
    current = sim.filesystem.device.read(block)
    assert current is not None
    sim.filesystem.tamper_block(block, 20, bytes([current[20] ^ 0xFF]))
    [alert] = sim.security.antivirus_scan().alerts
    assert alert.kind is AlertKind.TAMPERING and alert.blocks == (block,)
    check_simulator(sim)


def test_memory_to_io_page_out_and_page_in_become_swap_requests() -> None:
    sim = simulator()
    paging = sim.memory.paging
    paging.create(1, 5 * 4 * KIB)
    for page in (0, 1, 2, 3, 4, 0):
        paging.access(1, page * 4 * KIB, write=page == 0)
    kinds = [(r.operation, r.origin) for r in sim.io.pending]
    assert kinds == [
        (Operation.WRITE, "memória: swap-out do processo 1, página 0, slot 0"),
        (Operation.READ, "memória: swap-in do processo 1, página 0, slot 0"),
    ]
    check_simulator(sim)


def test_processes_to_memory_references_go_through_the_manager() -> None:
    sim = simulator()
    refs = tuple(PageReference(p) for p in (0, 1, 0, 2))
    sim.processes.create("p", 4, memory=12 * KIB, refs=refs)
    sim.processes.run(ticks=3)
    counters = sim.memory.paging.space(1).counters
    assert (counters.accesses, counters.hits, counters.faults) == (3, 1, 2)
    check_simulator(sim)


def test_processes_to_io_syscalls_wait_for_the_disk() -> None:
    sim = simulator()
    sim.processes.create("p", 3, syscalls=[Syscall(1, Operation.READ, track=40)])
    sim.processes.run(ticks=2)
    assert sim.processes.process(1).state is ProcessState.BLOCKED
    assert sim.processes._driver.current is not None  # type: ignore[union-attr]
    check_simulator(sim)
    sim.processes.run()
    assert sim.processes.process(1).state is ProcessState.DONE
    check_simulator(sim)


def test_processes_to_sync_contention_blocks_and_release_unblocks() -> None:
    sim = simulator()
    lock = [SyncOp(1, True, "m"), SyncOp(3, False, "m")]
    sim.processes.create("a", 4, sync=lock)
    sim.processes.create("b", 4, sync=lock)
    sim.processes.run(until=3)
    assert sim.processes.process(2).block_reason == "mutex m"
    check_simulator(sim)
    sim.processes.run()
    assert all(p.state is ProcessState.DONE for p in sim.processes.processes())
    check_simulator(sim)


def test_raid_maps_logical_blocks_to_member_disks() -> None:
    sim = simulator()
    raid = sim.storage.create_raid(RaidLevel.RAID5, 4, rows=4, unit_size=16)
    for block in range(6):
        sim.storage.raid_write(block, bytes([block]) * raid.unit_size)
    for block in range(6):
        disk, row = raid.locate(block)
        assert disk != raid.parity_disk(row)
        assert raid.unit(disk, row) == bytes([block]) * raid.unit_size


# --- §11.2: invariantes sob carga aleatória que mistura as etapas ---------------


@pytest.mark.parametrize("seed", range(12))
def test_invariants_hold_under_mixed_random_workloads(seed: int) -> None:
    rng = random.Random(seed)
    sim = simulator(seed)
    fs, memory, manager = sim.filesystem, sim.memory, sim.processes
    files: list[str] = []
    segments: list[str] = []
    for step in range(70):
        action = rng.choice(
            [
                "create",
                "write",
                "delete",
                "encrypt",
                "reserve",
                "release",
                "compact",
                "process",
                "run",
                "io",
            ]
        )
        before = snapshot(fs)
        try:
            if action == "create":
                path = f"/f{step}"
                fs.create(path, rng.randint(0, 3 * 4096))
                files.append(path)
            elif action == "write" and files:
                fs.write_file(
                    rng.choice(files),
                    bytes(rng.randrange(256) for _ in range(rng.randint(0, 6000))),
                )
            elif action == "delete" and files:
                fs.delete(files.pop(rng.randrange(len(files))))
            elif action == "encrypt" and files:
                fs.encrypt_file(rng.choice(files))
            elif action == "reserve":
                name = f"s{step}"
                memory.reserve(
                    name, rng.randint(256, 4 * KIB), fixed=rng.random() < 0.2
                )
                segments.append(name)
            elif action == "release" and segments:
                memory.release(segments.pop(rng.randrange(len(segments))))
            elif action == "compact":
                memory.compact()
            elif action == "process":
                burst = rng.randint(3, 7)
                pages = rng.randint(1, 3)
                sync = []
                if rng.random() < 0.4:
                    lock = rng.randint(1, burst - 2)
                    sync = [SyncOp(lock, True, "m"), SyncOp(lock + 1, False, "m")]
                free = [a for a in range(1, burst) if all(op.at != a for op in sync)]
                manager.create(
                    f"p{step}",
                    burst,
                    priority=rng.randint(1, 5),
                    arrival=rng.randint(0, 3),
                    memory=pages * 4 * KIB,
                    refs=tuple(
                        PageReference(rng.randrange(pages), rng.random() < 0.3)
                        for _ in range(3)
                    ),
                    syscalls=[
                        Syscall(free[0], Operation.READ, track=rng.randrange(200))
                    ]
                    if free and rng.random() < 0.5
                    else [],
                    sync=sync,
                )
            elif action == "run":
                manager.run(ticks=rng.randint(1, 8))
            elif action == "io":
                (sim.io.schedule if rng.random() < 0.7 else sim.io.clear)()
        except SimulatorError:
            if action in {"create", "write", "delete", "encrypt"}:
                assert snapshot(fs) == before  # falha sem efeitos parciais
            if action == "create":
                files.pop()
            if action == "reserve":
                segments.pop()
        check_simulator(sim)
    manager.run()  # tudo termina: a carga não tem deadlock
    assert not manager.active()
    check_simulator(sim)


# --- cenário integrado pela CLI ------------------------------------------------------


def run_scenario() -> str:
    out = io.StringIO()
    assert main(["--script", str(SCENARIO)], out=out) == EXIT_OK, out.getvalue()
    return out.getvalue()


def test_integrated_scenario_crosses_every_stage() -> None:
    output = run_scenario()
    for expected in (
        "autenticado como alice",
        "arquivo cifrado com AES-256-GCM",
        "'notas da reunião' não aparece em nenhum bloco do disco",
        "faz syscall de leitura (bloco",
        "desbloqueia (E/S #",
        "acessa a página 2 (escrita): page fault",
        "a posse passa a P",
        "gravada no swap",
        "lida do swap",
        "nenhum alerta: CRCs, hashes de referência e assinaturas conferem",
        "todos os processos concluídos",
    ):
        assert expected in output, expected
    assert "senha-da-alice" not in output and "senha-do-root" not in output


def test_integrated_scenario_is_reproducible() -> None:
    assert run_scenario() == run_scenario()
