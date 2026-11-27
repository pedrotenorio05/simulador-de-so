import io
import subprocess
import sys
from pathlib import Path

import pytest

from simulador_so.interfaces.cli.shell import (
    EXIT_COMMAND_FAILED,
    EXIT_OK,
    EXIT_USAGE,
    Shell,
    main,
)

SCENARIOS = Path(__file__).parent / "scenarios"


def run(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = main(list(argv), out=out)
    return code, out.getvalue()


def test_module_entry_point_prints_help() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "simulador_so", "--help"],
        capture_output=True,
        text=True,
        check=False,
        cwd=Path(__file__).parents[2],
        env={"PYTHONPATH": "src", "PYTHONIOENCODING": "utf-8"},
    )
    assert completed.returncode == 0
    assert "uso: simulador_so" in completed.stdout
    assert "Não é um kernel real" in completed.stdout
    assert "Geral:" in completed.stdout
    assert "sim_status" in completed.stdout


def test_sim_status_reports_seed_and_logical_clock() -> None:
    code, output = run("--seed", "7", "-c", "sim_status")
    assert code == EXIT_OK
    assert "semente (seed): 7" in output
    assert "relógio lógico: 0 ms" in output


def test_multiple_commands_run_in_the_same_session() -> None:
    code, output = run("-c", "sim_status", "-c", "help")
    assert code == EXIT_OK
    assert "semente (seed): 42" in output
    assert "Geral:" in output


def test_unexpected_error_stops_execution_with_failure_code() -> None:
    code, output = run("-c", "comando_inexistente", "-c", "sim_status")
    assert code == EXIT_COMMAND_FAILED
    assert "erro: comando desconhecido: 'comando_inexistente'" in output
    assert "interrompida em -c:1" in output
    assert "semente" not in output  # o segundo comando não executou


def test_negative_seed_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--seed", "-1"])
    assert exit_info.value.code == EXIT_USAGE
    assert "a semente não pode ser negativa" in capsys.readouterr().err


def test_missing_script_file_is_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = run("--script", str(tmp_path / "nao_existe.txt"))
    assert code == EXIT_USAGE
    assert "não foi possível ler o script" in capsys.readouterr().err


def test_foundation_scenario_runs_successfully() -> None:
    code, output = run(
        "--seed", "42", "--script", str(SCENARIOS / "etapa0_fundacao.txt")
    )
    assert code == EXIT_OK
    assert "> sim_status" in output
    assert "semente (seed): 42" in output
    assert "comando desconhecido: 'comando_inexistente'" in output
    assert "(falha esperada)" in output
    assert "argumentos não reconhecidos: argumento_extra" in output
    assert output.rstrip().endswith("Encerrando a sessão.")


def test_script_ignores_comments_and_blank_lines(
    shell: Shell, output: io.StringIO
) -> None:
    code = shell.run_script(["# comentário", "", "   ", "sim_status"])
    assert code == EXIT_OK
    assert "comentário" not in output.getvalue()
    assert "> sim_status" in output.getvalue()


def test_expected_failure_that_succeeds_fails_the_script(
    shell: Shell, output: io.StringIO
) -> None:
    code = shell.run_script(["! sim_status", "help"], source="teste.txt")
    assert code == EXIT_COMMAND_FAILED
    assert "deveria ter falhado" in output.getvalue()
    assert "teste.txt:1" in output.getvalue()
    assert "Geral:" not in output.getvalue()


def test_exit_stops_the_script(shell: Shell, output: io.StringIO) -> None:
    code = shell.run_script(["exit", "comando_inexistente"])
    assert code == EXIT_OK
    assert "comando desconhecido" not in output.getvalue()


def test_interactive_session_reports_errors_and_keeps_going(
    shell: Shell, output: io.StringIO
) -> None:
    lines = iter(["comando_inexistente", "", "sim_status", "exit"])
    code = shell.run_interactive(read_line=lambda prompt: next(lines))
    text = output.getvalue()
    assert code == EXIT_OK
    assert "Não é um kernel real" in text
    assert "erro: comando desconhecido" in text
    assert "semente (seed): 42" in text
    assert text.rstrip().endswith("Encerrando a sessão.")


def test_interactive_session_ends_on_eof(shell: Shell) -> None:
    def read_line(prompt: str) -> str:
        raise EOFError

    assert shell.run_interactive(read_line=read_line) == EXIT_OK
