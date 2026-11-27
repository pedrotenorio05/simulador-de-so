"""Etapa 1 pela CLI: disco simulado, alocação indexada e relatórios."""

import io
from pathlib import Path

import pytest

from simulador_so.app import Simulator
from simulador_so.interfaces.cli.shell import (
    EXIT_COMMAND_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    Shell,
    main,
)
from simulador_so.io.models import Operation

SCENARIO = Path(__file__).parent / "scenarios" / "etapa1_alocacao.txt"


def run(*commands: str, options: tuple[str, ...] = ()) -> tuple[int, str]:
    out = io.StringIO()
    argv = list(options)
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def section(output: str, command: str) -> str:
    """Saída de um comando ecoado num script, até o próximo comando."""
    after = output.split(f"> {command}\n", 1)[1]
    return after.split("\n> ", 1)[0]


def test_allocation_scenario() -> None:
    out = io.StringIO()
    code = main(["--script", str(SCENARIO)], out=out)
    output = out.getvalue()
    assert code == EXIT_OK, output

    # 4. 10 KiB em blocos de 4 KiB
    created = section(output, "create /app.log 10KiB")
    assert "blocos de dados: 2-4 (3 blocos)" in created
    assert "bloco de índice: 1 (overhead de metadados, não conta como dado)" in created
    assert "capacidade alocada a dados: 12 KiB (12288 B)" in created
    assert "fragmentação interna: 2 KiB (2048 B) — 50% do último bloco" in created

    # 8. blocos dispersos reaproveitados; fragmentação externa não se aplica
    assert "blocos de dados: 6, 9-11 (4 blocos)" in section(
        output, "create /grande 16KiB"
    )
    details = section(output, "fs_status --details")
    assert "   0  MIDDDIDI DDDD...." in details
    assert "  9-11   dado      /grande" in details
    assert "fragmentação externa: não se aplica à alocação indexada" in details
    assert "compactação: não necessária" in details

    # 5. disco cheio
    assert "espaço insuficiente para 4 KiB (4096 B)" in output
    assert "(falha esperada)" in output

    # 6. exclusão libera todos os blocos
    assert "arquivo removido: /grande (5 blocos liberados)" in output
    final = output.rsplit("> fs_status\n", 1)[1]
    assert "blocos: 6 livres, 6 de dados, 3 de índice" in final


def test_stat_does_not_read_content(shell: Shell, simulator: Simulator) -> None:
    shell.run_script(["create /f 1KiB", "stat /f"])
    names = [event.name for event in simulator.events.history]
    assert "fs/file_created" in names
    assert "fs/file_read" not in names  # stat não lê o conteúdo
    assert all(r.operation is Operation.WRITE for r in simulator.io.pending)


def test_read_file_reports_blocks_and_content() -> None:
    _, output = run("create /f 0", "write_file /f 'olá'", "read_file /f")
    read = output.split("arquivo: /f\n", 1)[1]
    assert "tamanho lógico: 4 B" in read  # "olá" tem 4 bytes em UTF-8
    assert "blocos de dados: 2 (1 bloco)" in read
    assert read.rstrip().endswith("---\nolá")


def test_disk_geometry_from_program_options() -> None:
    code, output = run("fs_status", options=("--block-size", "1KiB", "--blocks", "64"))
    assert code == EXIT_OK
    assert "disco: 64 blocos de 1 KiB = 64 KiB (65536 B)" in output


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (("--block-size", "3000"), "potência de 2"),
        (("--block-size", "256B"), "potência de 2"),
        (("--blocks", "2"), "total de blocos deve estar entre 3"),
    ],
)
def test_invalid_geometry_is_a_usage_error(
    options: tuple[str, ...], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = run("pwd", options=options)
    assert code == EXIT_USAGE
    assert message in capsys.readouterr().err


def test_fs_format_resets_tree_and_session() -> None:
    code, output = run(
        "mkdir -p /a/b",
        "cd /a/b",
        "fs_format --block-size 512B --blocks 40 --reserved 2",
        "pwd",
        "tree /",
        "fs_status",
    )
    assert code == EXIT_OK
    assert (
        "sistema de arquivos formatado com alocação indexada: "
        "40 blocos de 512 B = 20 KiB (20480 B), "
        "2 reservados a metadados; todo o conteúdo anterior foi apagado"
    ) in output
    assert "\n/\n" in output  # pwd voltou à raiz
    assert "0 diretórios, 0 arquivos" in output
    assert "blocos: 38 livres, 0 de dados, 0 de índice, 2 reservados" in output


def test_fs_format_rejects_invalid_geometry_and_keeps_state() -> None:
    code, output = run("mkdir /mantido", "fs_format --blocks 1", "tree /")
    assert code == EXIT_COMMAND_FAILED
    assert "total de blocos deve estar entre 3" in output
    _, kept = run("mkdir /mantido", "! fs_format --blocks 1", "tree /")
    assert "mantido/" in kept


def test_no_space_message_explains_the_count() -> None:
    code, output = run(
        "fs_format --blocks 4", "create /a 8KiB", "create /b 1", options=()
    )
    assert code == EXIT_COMMAND_FAILED
    assert "são necessários 2 blocos livres (1 de dados + 1 de índice), há 0" in output


def test_file_too_large_message() -> None:
    _, output = run("fs_format --block-size 512B --blocks 400", "create /x 65KiB")
    assert "excede o máximo de 64 KiB da alocação indexada de nível único" in output
    assert "128 ponteiros de 4 B por bloco de índice" in output
