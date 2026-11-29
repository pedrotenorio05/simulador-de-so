"""Etapa 4 pela CLI: região reservada."""

import io

from simulador_so.app import build_simulator
from simulador_so.config import SimulatorConfig
from simulador_so.interfaces.cli.shell import EXIT_OK, main

FRAGMENTED = (
    "mem_reserve escalonador 2KiB --fixed",
    "mem_reserve driver 3KiB",
    "mem_reserve monitor 2KiB",
    "mem_reserve log 4KiB",
    "mem_release driver",
    "mem_release monitor",
)


def run(*commands: str) -> tuple[int, str]:
    out = io.StringIO()
    argv: list[str] = []
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def test_status_shows_the_hybrid_layout() -> None:
    code, text = run("mem_status")
    assert code == EXIT_OK, text
    assert "região reservada: 0x00000–0x03FFF, 16 KiB, contígua" in text
    assert (
        "região dinâmica:  0x04000–0x07FFF, 16 KiB: molduras 4 a 7 (4 × 4 KiB)" in text
    )
    assert "núcleo (#0): 0x00000–0x00FFF, 4 KiB (4096 B), fixo, protegido" in text


def test_fragmentation_blocks_a_request_until_compaction() -> None:
    code, text = run(
        *FRAGMENTED,
        "!mem_reserve backup 6KiB",
        "mem_compact",
        "mem_reserve backup 6KiB",
    )
    assert code == EXIT_OK, text
    assert (
        "o maior intervalo livre tem 5 KiB (5120 B); há 6 KiB (6144 B) livres" in text
    )
    assert "log (#4): 0x02C00 → 0x01800 (4 KiB (4096 B))" in text
    assert "backup (#5): 0x02800–0x03FFF, 6 KiB (6144 B), realocável" in text


def test_status_reports_external_fragmentation() -> None:
    code, text = run(*FRAGMENTED, "mem_status")
    assert code == EXIT_OK, text
    assert "livre: 6 KiB (6144 B) em 2 intervalos; maior intervalo livre: 5 KiB" in text
    assert "fragmentação externa: 16,7% do espaço livre fica fora do maior" in text


def test_best_fit_can_be_selected() -> None:
    code, text = run(
        "mem_reserve a 3KiB",
        "mem_reserve b 1KiB",
        "mem_reserve c 1KiB",
        "mem_reserve d 1KiB",
        "mem_release a",
        "mem_release c",
        "mem_fit best-fit",
        "mem_reserve novo 1KiB",
        "!mem_fit worst-fit",
    )
    assert code == EXIT_OK, text
    assert "segmento reservado (best-fit): novo (#5): 0x02000–0x023FF" in text


def test_kernel_cannot_be_released_and_names_are_checked() -> None:
    code, text = run("!mem_release núcleo", "!mem_release fantasma", "!mem_reserve x 0")
    assert code == EXIT_OK, text
    assert "'núcleo' é protegido" in text
    assert "segmento inexistente" in text


def test_reserved_region_publishes_events() -> None:
    simulator = build_simulator(SimulatorConfig())
    memory = simulator.memory
    memory.reserve("a", 1024)
    memory.reserve("b", 1024)
    memory.release("a")
    memory.compact()
    events = [
        (e.name, e.data) for e in simulator.events.history if e.source == "memory"
    ]
    assert [name for name, _ in events] == [
        "memory/segment_allocated",
        "memory/segment_allocated",
        "memory/segment_released",
        "memory/compacted",
    ]
    assert events[-1][1]["moves"] == ((2, 5 * 1024, 4 * 1024),)
