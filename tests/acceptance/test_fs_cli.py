"""Etapa 1 pela CLI: o programa executado de ponta a ponta."""

import io
from itertools import pairwise
from pathlib import Path

from simulador_so.interfaces.cli.shell import EXIT_COMMAND_FAILED, EXIT_OK, Shell, main

SCENARIO = Path(__file__).parent / "scenarios" / "etapa1_fs.txt"


def run(*commands: str) -> tuple[int, str]:
    out = io.StringIO()
    argv: list[str] = []
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def test_scenario_runs_and_produces_expected_tree() -> None:
    out = io.StringIO()
    code = main(["--script", str(SCENARIO)], out=out)
    output = out.getvalue()

    assert code == EXIT_OK, output
    # 1. árvore com o arquivo criado
    assert "arquivo criado: /sistema/logs/app.log — 10 KiB (10240 B)" in output
    assert "└── sistema/\n    └── logs/\n        └── app.log (10 KiB)" in output
    # 2. resolução de caminhos (saída de cada pwd, na ordem)
    pwd_outputs = [
        line for previous, line in pairwise(output.splitlines()) if previous == "> pwd"
    ]
    assert pwd_outputs == ["/sistema", "/sistema/logs", "/sistema", "/sistema", "/"]
    # 3. rejeições previstas
    assert "não encontrado: /naoexiste" in output
    assert output.count("já existe: /sistema") == 3
    assert "é um diretório: /sistema/logs (use rmdir)" in output
    assert "diretório não vazio: /sistema" in output
    assert "o diretório raiz não pode ser removido" in output
    # mv: renomeia e move sem copiar blocos
    assert (
        "arquivo movido: /sistema/logs/app.log → /sistema/logs/sistema.log "
        "(mesmo inode 4; nenhum bloco de dados foi copiado)"
    ) in output
    assert "não é possível mover /sistema para dentro dele mesmo" in output
    # conteúdo real e mkdir -p
    assert "sistema inicializado" in output
    assert "diretório já existe: /home/pedro" in output
    assert output.rstrip().endswith("diretório de trabalho: /")


def test_scenario_output_is_reproducible() -> None:
    outputs = []
    for _ in range(2):
        out = io.StringIO()
        main(["--seed", "3", "--script", str(SCENARIO)], out=out)
        outputs.append(out.getvalue())
    assert outputs[0] == outputs[1]


def test_relative_paths_follow_the_session_cwd() -> None:
    code, output = run(
        "mkdir -p /a/b",
        "cd /a/b",
        "create ../irmao.txt 1",
        "mkdir filho",
        "tree /a",
    )
    assert code == EXIT_OK
    assert "arquivo criado: /a/irmao.txt" in output
    assert "diretório criado: /a/b/filho" in output


def test_create_accepts_units_and_rejects_ambiguous_ones() -> None:
    code, output = run("create /x 1MiB", "create /y 1MB")
    assert code == EXIT_COMMAND_FAILED
    assert "arquivo criado: /x — 1 MiB (1048576 B)" in output
    assert "unidade 'MB' é ambígua" in output


def test_missing_arguments_show_usage() -> None:
    code, output = run("create /x")
    assert code == EXIT_COMMAND_FAILED
    assert "argumentos obrigatórios ausentes: tamanho" in output
    assert "uso: create caminho tamanho" in output


def test_cannot_remove_the_working_directory() -> None:
    code, output = run("mkdir /a", "cd /a", "rmdir /a")
    assert code == EXIT_COMMAND_FAILED
    assert "diretório em uso como diretório de trabalho: /a" in output


def test_read_file_distinguishes_synthetic_and_stored_content() -> None:
    _, synthetic = run("create /s 2KiB", "read_file /s")
    assert "tamanho lógico: 2 KiB (2048 B)\nconteúdo: sintético" in synthetic
    assert "os blocos estão alocados, mas sem bytes reais" in synthetic

    _, stored = run("create /t 0", "write_file /t 'linha 1'", "read_file /t")
    assert "conteúdo: armazenado" in stored
    assert stored.rstrip().endswith("---\nlinha 1")


def test_empty_stored_file() -> None:
    _, output = run("create /t 9", "write_file /t ''", "read_file /t")
    assert "arquivo gravado: /t — 0 B (antes: 9 B)" in output
    assert "(arquivo vazio)" in output


def test_fs_status_summarizes_tree_and_disk() -> None:
    _, output = run(
        "mkdir /d",
        "create /d/a 10KiB",
        "create /d/b 1",
        "write_file /d/b oi",
        "fs_status",
    )
    assert "Sistema de arquivos simulado — alocação indexada" in output
    assert "disco: 1024 blocos de 4 KiB = 4 MiB (4194304 B)" in output
    assert (
        "blocos: 1017 livres, 4 de dados, 2 de índice, 1 reservado a metadados"
        in output
    )
    assert (
        "árvore: 2 diretórios (incluindo /), 2 arquivos (1 sintético, "
        "1 com conteúdo armazenado)"
    ) in output
    assert "tamanho lógico dos arquivos: 10 KiB (10242 B)" in output
    assert "capacidade alocada a dados: 16 KiB (16384 B)" in output
    assert "fragmentação interna total: 6 KiB (6142 B)" in output
    assert "fragmentação externa: não se aplica à alocação indexada" in output
    assert "compactação: não necessária" in output
    assert "mapa de blocos" not in output  # só com --details


def test_help_lists_filesystem_commands() -> None:
    _, output = run("help")
    section = output.split("Etapa 1 — Sistema de arquivos:")[1]
    for name in (
        "mkdir",
        "rmdir",
        "create",
        "write_file",
        "read_file",
        "delete",
        "tree",
    ):
        assert f"  {name}" in section


def test_interactive_prompt_shows_the_working_directory(
    shell: Shell, output: io.StringIO
) -> None:
    prompts: list[str] = []
    lines = iter(["mkdir /dados", "cd /dados", "exit"])

    def read_line(prompt: str) -> str:
        prompts.append(prompt)
        return next(lines)

    shell.run_interactive(read_line=read_line)
    assert prompts == ["root@simso:/> ", "root@simso:/> ", "root@simso:/dados> "]
