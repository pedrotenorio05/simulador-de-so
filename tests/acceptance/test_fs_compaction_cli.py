"""Etapa 1 pela CLI: alocação contígua, fragmentação externa e compactação."""

import io
from pathlib import Path

import pytest

from simulador_so.interfaces.cli.shell import (
    EXIT_COMMAND_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    main,
)

SCENARIO = Path(__file__).parent / "scenarios" / "etapa1_contigua.txt"


def run(*commands: str, options: tuple[str, ...] = ()) -> tuple[int, str]:
    out = io.StringIO()
    argv = list(options)
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def section(output: str, command: str, occurrence: int = 0) -> str:
    """Saída do n-ésimo eco de um comando no script, até o próximo comando."""
    after = output.split(f"> {command}\n")[occurrence + 1]
    return after.split("\n> ", 1)[0]


def test_item7_scenario() -> None:
    out = io.StringIO()
    code = main(["--script", str(SCENARIO)], out=out)
    output = out.getvalue()
    assert code == EXIT_OK, output

    holes = section(output, "fs_status --details")
    assert "Sistema de arquivos simulado — alocação contígua" in holes
    assert (
        "fragmentação externa: 5 blocos livres divididos em 3 trechos; o maior tem 2"
    ) in holes
    assert "espaço livre fora do maior trecho contíguo: 60%" in holes
    assert "compactação: necessária" in holes
    assert "   0  MDD..DD. .DD." in holes

    assert (
        "fragmentação externa: 12 KiB (12288 B) precisa de 3 blocos contíguos; "
        "há 5 livres no total, mas o maior trecho livre tem 2"
    ) in output

    compaction = section(output, "fs_compact")
    assert "compactação concluída: 2 arquivos movidos, 4 blocos copiados" in compaction
    assert "/c: blocos 5-6 → 3-4" in compaction
    assert "/e: blocos 9-10 → 5-6" in compaction
    assert "espaço livre depois: 5 blocos livres em 1 trecho (maior: 5)" in compaction
    assert "blocos de dados: 3-4 (2 blocos)" in section(output, "stat /c")
    assert "blocos de dados: 5-6 (2 blocos)" in section(output, "stat /e")

    assert "blocos de dados: 7-9 (3 blocos)" in section(output, "create /grande 12KiB")
    final = section(output, "fs_status --details", occurrence=1)
    assert "fragmentação externa: nenhuma" in final
    assert "compactação: não necessária" in final
    assert "disco já compactado" in section(output, "fs_compact", occurrence=1)


def test_contiguous_files_have_no_index_block() -> None:
    _, output = run("create /f 10KiB", options=("--allocation", "contigua"))
    assert "blocos de dados: 1-3 (3 blocos)" in output
    assert "bloco de índice" not in output
    assert "fragmentação interna: 2 KiB (2048 B)" in output


def test_compaction_is_refused_on_indexed_allocation() -> None:
    code, output = run("create /f 1KiB", "fs_compact")
    assert code == EXIT_COMMAND_FAILED
    assert "compactação não se aplica à alocação indexada" in output


def test_fs_format_can_switch_strategy() -> None:
    _, output = run(
        "fs_format --allocation contigua --blocks 8",
        "fs_status",
        "fs_format",
        "fs_status",
    )
    assert "formatado com alocação contígua: 8 blocos" in output
    assert "formatado com alocação indexada: 1024 blocos" in output


def test_unknown_strategy_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--allocation", "encadeada", "-c", "pwd"])
    assert exit_info.value.code == EXIT_USAGE
    assert "estratégia de alocação desconhecida: 'encadeada'" in capsys.readouterr().err


def test_help_lists_compaction() -> None:
    _, output = run("help")
    assert "  fs_compact" in output
