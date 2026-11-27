"""Apresentação textual: transforma resultados e erros em linhas de saída.

Nada aqui altera estado; são apenas funções de formatação.
"""

import re

from simulador_so import __version__
from simulador_so.domain.errors import SimulatorError
from simulador_so.interfaces.cli.commands import Command, CommandRegistry

DISCLAIMER = (
    "Simulador didático em espaço de usuário: disco, RAM, CPU e processos são "
    "abstrações em Python. Não é um kernel real."
)


def banner() -> str:
    return f"Simulador de SO v{__version__}. {DISCLAIMER}"


def render_error(error: SimulatorError) -> str:
    return f"erro: {error.message}"


_SECRET_OPTION = re.compile(r"(--password|--current)(\s+|=)(\"[^\"]*\"|'[^']*'|\S+)")


def redact_secrets(line: str) -> str:
    """Mascara os valores de ``--password`` e ``--current`` numa linha."""
    return _SECRET_OPTION.sub(r"\1\2****", line)


def render_echo(line: str) -> str:
    """Eco de um comando lido de script, para a saída parecer uma sessão.

    Senhas nunca são ecoadas: os valores de ``--password`` e ``--current``
    aparecem como ``****``.
    """
    return f"> {redact_secrets(line)}"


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
