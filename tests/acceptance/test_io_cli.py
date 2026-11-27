"""Etapa 2 pela CLI: requisições de disco e escalonamento."""

import io
from pathlib import Path

from simulador_so.interfaces.cli.shell import EXIT_COMMAND_FAILED, EXIT_OK, main

SCENARIO = Path(__file__).parent / "scenarios" / "etapa2_io.txt"


def run(*commands: str) -> tuple[int, str]:
    out = io.StringIO()
    argv: list[str] = []
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def section(output: str, command: str, occurrence: int = 0) -> str:
    after = output.split(f"> {command}\n")[occurrence + 1]
    return after.split("\n> ", 1)[0]


def test_io_scenario() -> None:
    out = io.StringIO()
    code = main(["--script", str(SCENARIO)], out=out)
    output = out.getvalue()
    assert code == EXIT_OK, output

    # 1. requisições rastreáveis a partir do FS
    queue = section(output, "disk_status")
    assert "#1 gravação na trilha 1, bloco 1 (fs:/dados.bin (gravação))" in queue
    assert "#4 leitura na trilha 2, bloco 2 (fs:/dados.bin (leitura))" in queue

    # 2. SSTF
    sstf = section(output, "io_schedule --algorithm sstf --head 53")
    assert "ordem: 53 → 37 → 14 → 98 → 122 → 183" in sstf
    assert "deslocamento total: 208 trilhas" in sstf

    # 3. FCFS
    fcfs = section(output, "io_schedule --algorithm fcfs --head 53")
    assert "ordem: 53 → 98 → 183 → 37 → 122 → 14" in fcfs
    assert "deslocamento total: 469 trilhas" in fcfs

    # 4. SCAN e C-SCAN
    scan = section(output, "io_schedule --algorithm scan --head 53 --direction up")
    assert "ordem: 53 → 98 → 122 → 183 → 199 → 37 → 14" in scan
    assert "183 → 199       16  — até o limite" in scan
    assert "cabeça ao final: trilha 14, sentido decrescente" in scan
    cscan = section(output, "io_schedule --algorithm cscan --head 53 --direction up")
    assert "ordem: 53 → 98 → 122 → 183 → 199 → 0 → 14 → 37" in cscan
    assert "382 trilhas; inclui 16 até o limite e 199 de retorno" in cscan

    compare = section(output, "io_compare --head 53 --direction up")
    assert "SSTF      208 trilhas  ← menor" in compare
    assert "nada é alterado" in compare
    final = section(output, "disk_status", occurrence=1)
    assert "fila: 0 requisições pendentes" in final


def test_submit_by_block_converts_to_track() -> None:
    _, output = run("io_submit write -b 512 1023", "disk_status")
    assert "#1 gravação na trilha 100, bloco 512 (manual)" in output
    assert "#2 gravação na trilha 199, bloco 1023 (manual)" in output


def test_submit_validates_every_position_before_queueing() -> None:
    code, output = run("io_submit read 10 500 20", "disk_status")
    assert code == EXIT_COMMAND_FAILED
    assert "trilha 500 fora do disco (0 a 199)" in output
    _, kept = run("! io_submit read 10 500 20", "disk_status")
    assert "fila: 0 requisições pendentes" in kept


def test_head_persists_between_batches() -> None:
    _, output = run(
        "io_submit read 120",
        "io_schedule --head 100",
        "io_submit read 110",
        "io_schedule",
    )
    second = output.rsplit("escalonamento", 1)[1]
    assert "cabeça inicial na trilha 120" in second


def test_compare_with_empty_queue() -> None:
    code, output = run("io_compare")
    assert code == EXIT_OK
    assert "fila vazia: nada para comparar" in output


def test_unknown_algorithm_shows_options() -> None:
    code, output = run("io_schedule -a look")
    assert code == EXIT_COMMAND_FAILED
    assert "opções: fcfs, sstf, scan, cscan" in output


def test_help_lists_io_commands() -> None:
    _, output = run("help")
    section_text = output.split("Etapa 2 — Entrada/Saída:")[1]
    for name in ("io_submit", "io_schedule", "io_compare", "disk_status", "io_clear"):
        assert f"  {name}" in section_text
