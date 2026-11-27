"""Comandos gerais da sessão: ajuda, estado do simulador e encerramento."""

import argparse

from simulador_so import __version__
from simulador_so.domain.units import format_ms
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.renderer import (
    DISCLAIMER,
    render_command_help,
    render_command_overview,
)


def _configure_help(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "topic", nargs="?", help="comando a detalhar (omita para listar todos)"
    )


def _help(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    if args.topic is None:
        lines = render_command_overview(context.registry)
        lines += ["", "Use 'help <comando>' para ver os argumentos de um comando."]
        return CommandResult.of(*lines)
    return CommandResult.of(*render_command_help(context.registry.get(args.topic)))


def _sim_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    return CommandResult.of(
        f"Simulador de SO v{__version__}",
        DISCLAIMER,
        f"semente (seed): {simulator.config.seed}",
        f"relógio lógico: {format_ms(simulator.clock.now)}",
        f"eventos registrados: {len(simulator.events)}",
    )


def _exit(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult(lines=("Encerrando a sessão.",), exit_requested=True)


def register(registry: CommandRegistry) -> None:
    registry.register(
        Command(
            name="help",
            group=CommandGroup.GENERAL,
            summary="lista os comandos ou detalha um deles",
            handler=_help,
            configure=_configure_help,
        )
    )
    registry.register(
        Command(
            name="sim_status",
            group=CommandGroup.GENERAL,
            summary="mostra semente, relógio lógico e eventos da simulação",
            handler=_sim_status,
        )
    )
    registry.register(
        Command(
            name="exit",
            group=CommandGroup.GENERAL,
            summary="encerra a sessão",
            handler=_exit,
            aliases=("quit",),
        )
    )
