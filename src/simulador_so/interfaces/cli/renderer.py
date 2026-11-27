"""Apresentação textual: transforma resultados e erros em linhas de saída.

Nada aqui altera estado; são apenas funções de formatação.
"""

from simulador_so import __version__
from simulador_so.domain.errors import SimulatorError
from simulador_so.domain.units import format_bytes
from simulador_so.filesystem.service import FileInfo, FileSystemStatus, TreeEntry
from simulador_so.interfaces.cli.commands import Command, CommandRegistry

DISCLAIMER = (
    "Simulador didático em espaço de usuário: disco, RAM, CPU e processos são "
    "abstrações em Python. Não é um kernel real."
)


def banner() -> str:
    return f"Simulador de SO v{__version__}. {DISCLAIMER}"


def render_error(error: SimulatorError) -> str:
    return f"erro: {error.message}"


def render_echo(line: str) -> str:
    """Eco de um comando lido de script, para a saída parecer uma sessão."""
    return f"> {line}"


def render_command_overview(registry: CommandRegistry) -> list[str]:
    """Lista de comandos agrupada por etapa."""
    lines: list[str] = []
    for group, commands in registry.by_group().items():
        if lines:
            lines.append("")
        lines.append(f"{group.value}:")
        width = max(len(command.name) for command in commands)
        for command in commands:
            lines.append(f"  {command.name.ljust(width)}  {command.summary}")
    return lines


def render_command_help(command: Command) -> list[str]:
    lines = [f"uso: {command.usage()}", "", command.summary]
    if command.aliases:
        lines.append(f"apelidos: {', '.join(command.aliases)}")
    parser = command.build_parser()
    actions = [action for action in parser._actions if action.help]
    if actions:
        lines.append("")
        lines.append("argumentos:")
        for action in actions:
            label = ", ".join(action.option_strings) or action.dest
            lines.append(f"  {label}: {action.help}")
    return lines


# --- Sistema de arquivos -----------------------------------------------------


def plural(count: int, singular: str, plural_form: str) -> str:
    return f"{count} {singular if count == 1 else plural_form}"


def render_size(size: int) -> str:
    """Tamanho com a unidade escolhida e, quando há arredondamento, os bytes."""
    return format_bytes(size, exact=size >= 1024)


def render_tree(root: TreeEntry) -> list[str]:
    """Árvore no estilo do utilitário ``tree``, com resumo de contagens."""
    if not root.is_directory:
        return [_tree_label(root, root.path)]
    lines = [root.path]
    directories = files = 0

    def walk(children: tuple[TreeEntry, ...], prefix: str) -> None:
        nonlocal directories, files
        for index, child in enumerate(children):
            last = index == len(children) - 1
            lines.append(f"{prefix}{'└── ' if last else '├── '}{_tree_label(child)}")
            if child.is_directory:
                directories += 1
                walk(child.children, prefix + ("    " if last else "│   "))
            else:
                files += 1

    walk(root.children, "")
    lines.append("")
    lines.append(
        f"{plural(directories, 'diretório', 'diretórios')}, "
        f"{plural(files, 'arquivo', 'arquivos')}"
    )
    return lines


def _tree_label(entry: TreeEntry, name: str | None = None) -> str:
    label = name if name is not None else entry.name
    if entry.is_directory:
        return f"{label}/"
    assert entry.size is not None
    return f"{label} ({format_bytes(entry.size)})"


def render_file_contents(info: FileInfo) -> list[str]:
    lines = [
        f"arquivo: {info.path}",
        f"tamanho lógico: {render_size(info.size)}",
        f"conteúdo: {info.content_mode.value}",
    ]
    if info.content is None:
        lines.append(
            "(arquivo sintético: só o tamanho lógico é simulado, não há bytes)"
        )
    elif not info.content:
        lines.append("(arquivo vazio)")
    else:
        lines.append("---")
        lines.extend(info.content.decode("utf-8", errors="replace").splitlines())
    return lines


def render_fs_status(status: FileSystemStatus, cwd: str) -> list[str]:
    return [
        "Sistema de arquivos simulado — árvore lógica",
        f"diretórios: {status.directories} (incluindo /)",
        f"arquivos: {status.files} "
        f"({plural(status.synthetic_files, 'sintético', 'sintéticos')}, "
        f"{status.stored_files} com conteúdo armazenado)",
        f"tamanho lógico total: {render_size(status.logical_bytes)}",
        f"bytes armazenados em memória: {render_size(status.stored_bytes)}",
        "alocação em blocos de disco: não implementada nesta versão",
        f"diretório de trabalho: {cwd}",
    ]
