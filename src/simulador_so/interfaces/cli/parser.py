"""Interpretação de texto: argumentos do programa e linhas de comando da sessão."""

import argparse
import shlex
import sys
from dataclasses import dataclass
from typing import NoReturn

from simulador_so.config import (
    DEFAULT_SEED,
    FileSystemConfig,
    MemoryConfig,
    ProcessConfig,
)
from simulador_so.domain.units import format_bytes
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandError,
    CommandRegistry,
    PortugueseHelpFormatter,
    translate_argparse_message,
)
from simulador_so.interfaces.cli.fs_commands import (
    add_allocation_option,
    non_negative_int_argument,
    positive_int_argument,
    size_argument,
)
from simulador_so.interfaces.cli.renderer import DISCLAIMER, render_command_overview

_HELP_FLAGS = frozenset({"-h", "--help"})


@dataclass(frozen=True, slots=True)
class ParsedCommand:
    """Comando identificado e seus argumentos já convertidos em tipos Python."""

    command: Command
    args: argparse.Namespace


def parse_command_line(registry: CommandRegistry, line: str) -> ParsedCommand | None:
    """Converte uma linha digitada em um :class:`ParsedCommand`.

    Devolve ``None`` para linha vazia. ``<comando> -h`` é tratado como
    ``help <comando>``.
    """
    try:
        tokens = shlex.split(line, comments=False)
    except ValueError as error:
        raise CommandError(f"linha de comando inválida: {error}") from None
    if not tokens:
        return None
    name, arguments = tokens[0], tokens[1:]
    command = registry.get(name)
    if _HELP_FLAGS.intersection(arguments):
        return ParsedCommand(registry.get("help"), argparse.Namespace(topic=name))
    return ParsedCommand(command, command.build_parser().parse_args(arguments))


class _ProgramArgumentParser(argparse.ArgumentParser):
    """Parser do programa com mensagens de erro em português."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: erro: {translate_argparse_message(message)}\n")


def _seed(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"semente inválida: {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError("a semente não pode ser negativa")
    return value


def build_program_parser(registry: CommandRegistry) -> argparse.ArgumentParser:
    """Parser dos argumentos de ``python -m simulador_so``."""
    epilog = "\n".join(
        [
            "comandos da sessão:",
            *(
                f"  {line}" if line else ""
                for line in render_command_overview(registry)
            ),
            "",
            "Sem --script nem -c, abre uma sessão interativa.",
        ]
    )
    parser = _ProgramArgumentParser(
        prog="simulador_so",
        description=DISCLAIMER,
        epilog=epilog,
        formatter_class=PortugueseHelpFormatter,
        add_help=False,
    )
    parser._optionals.title = "opções"
    parser.add_argument(
        "-h", "--help", action="help", help="mostra esta ajuda e encerra"
    )
    parser.add_argument(
        "--seed",
        type=_seed,
        default=DEFAULT_SEED,
        help=f"semente do gerador pseudoaleatório (padrão: {DEFAULT_SEED})",
    )
    defaults = FileSystemConfig()
    parser.add_argument(
        "--block-size",
        type=size_argument,
        default=defaults.block_size,
        metavar="TAMANHO",
        help=f"tamanho do bloco do disco simulado (padrão: "
        f"{format_bytes(defaults.block_size)}; ex.: 512B, 1KiB)",
    )
    parser.add_argument(
        "--blocks",
        type=positive_int_argument,
        default=defaults.total_blocks,
        metavar="N",
        help=f"total de blocos do disco simulado (padrão: {defaults.total_blocks})",
    )
    add_allocation_option(parser)
    memory = MemoryConfig()
    parser.add_argument(
        "--page-size",
        type=size_argument,
        default=memory.page_size,
        metavar="TAMANHO",
        help="tamanho de página e de moldura (padrão: "
        f"{format_bytes(memory.page_size)})",
    )
    parser.add_argument(
        "--frames",
        type=positive_int_argument,
        default=memory.frame_count,
        metavar="N",
        help=f"molduras da região dinâmica (padrão: {memory.frame_count})",
    )
    parser.add_argument(
        "--swap-slots",
        type=non_negative_int_argument,
        default=memory.swap_slots,
        metavar="N",
        help=f"slots de swap, uma página cada (padrão: {memory.swap_slots})",
    )
    process = ProcessConfig()
    parser.add_argument(
        "--quantum",
        type=positive_int_argument,
        default=process.quantum,
        metavar="MS",
        help=f"quantum do Round-Robin, em ms (padrão: {process.quantum})",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--script",
        metavar="ARQUIVO",
        help="executa os comandos de um arquivo, um por linha",
    )
    source.add_argument(
        "-c",
        "--command",
        dest="commands",
        action="append",
        metavar="COMANDO",
        help="executa um comando e encerra (pode ser repetido)",
    )
    return parser
