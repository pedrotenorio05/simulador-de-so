"""Etapa 2 pela CLI: RAID e SSD."""

import io
from pathlib import Path

from simulador_so.interfaces.cli.shell import EXIT_COMMAND_FAILED, EXIT_OK, main

SCENARIO = Path(__file__).parent / "scenarios" / "etapa2_armazenamento.txt"


def run(*commands: str) -> tuple[int, str]:
    out = io.StringIO()
    argv: list[str] = []
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def section(output: str, command: str, occurrence: int = 0) -> str:
    after = output.split(f"> {command}\n")[occurrence + 1]
    return after.split("\n> ", 1)[0]


def test_storage_scenario() -> None:
    out = io.StringIO()
    code = main(["--script", str(SCENARIO)], out=out)
    output = out.getvalue()
    assert code == EXIT_OK, output

    # 5. RAID 0
    assert "erro: RAID 0 falho (disco 1 indisponível)" in output
    assert "RAID 0 não tem redundância" in output
    # 6. RAID 1
    assert "bloco 2: 'cópia segura'" in section(output, "raid_read 2")
    assert "4 faixas copiadas de um espelho ativo" in output
    # 7. RAID 5
    first = section(output, "raid_status --details")
    assert "  1      D2        P         D3" in first
    assert "faixa 0: 0x00010000000000000000000000000000" in first  # 'b0' ⊕ 'b1'
    reconstructed = section(output, "raid_read 0")
    assert "bloco 0: 'b0'" in reconstructed
    assert "XOR das unidades dos discos 1, 2" in reconstructed
    assert "4 faixas recalculadas por XOR dos outros discos" in output
    second = section(output, "raid_status --details", occurrence=1)
    assert "estado: ótimo" in second
    assert "erro: RAID 5 falho (discos 0, 2 indisponíveis)" in output
    assert "o arranjo está falho: não há membros suficientes" in output
    # 8. SSD: mesma carga, desgaste concentrado x distribuído
    plain = section(output, "ssd_status", occurrence=0)
    leveled = section(output, "ssd_status", occurrence=1)
    assert "política: sem nivelamento" in plain
    assert "desgaste: máximo 57, mínimo 0, diferença 57" in plain
    assert "política: com nivelamento" in leveled
    assert "desgaste: máximo 18, mínimo 12, diferença 6" in leveled
    assert "16 trocas de nivelamento" in leveled


def test_raid5_small_write_shows_four_physical_operations() -> None:
    _, output = run("raid_create 5", "raid_write 3 x")
    assert "bloco 3 gravado no RAID 5 (faixa 1, disco 2)" in output
    assert "operações físicas (4):" in output
    assert "  gravação  disco 1, faixa 1 (paridade)" in output


def test_raid_commands_require_an_array() -> None:
    code, output = run("raid_status")
    assert code == EXIT_COMMAND_FAILED
    assert "nenhum arranjo RAID criado (use raid_create)" in output


def test_raid5_needs_three_disks() -> None:
    code, output = run("raid_create 5 --disks 2")
    assert code == EXIT_COMMAND_FAILED
    assert "RAID 5 exige ao menos 3 discos" in output


def test_raid_text_too_long_for_a_block() -> None:
    code, output = run("raid_create 1", "raid_write 0 " + "x" * 17)
    assert code == EXIT_COMMAND_FAILED
    assert "não cabem num bloco de 16 B" in output


def test_ssd_write_reports_out_of_place_updates() -> None:
    _, output = run(
        "ssd_create", "ssd_write 0 --data v1", "ssd_write 0 --data v2", "ssd_read 0"
    )
    assert "página lógica 0 → bloco 0, página 1 (versão anterior em bloco 0" in output
    assert "página lógica 0 (bloco 0, página 1): 'v2'" in output


def test_ssd_write_validates_every_page_first() -> None:
    code, output = run("ssd_create", "ssd_write 0 99", "ssd_status")
    assert code == EXIT_COMMAND_FAILED
    assert "página lógica 99 fora do SSD" in output
    _, kept = run("ssd_create", "! ssd_write 0 99", "ssd_status")
    # ssd_create e ssd_status mostram o contador: nada foi gravado
    assert kept.count("gravações: 0 pedidas, 0 na flash") == 2


def test_help_lists_storage_commands() -> None:
    _, output = run("help")
    for name in (
        "raid_create",
        "raid_fail",
        "raid_rebuild",
        "raid_status",
        "ssd_status",
    ):
        assert f"  {name}" in output
