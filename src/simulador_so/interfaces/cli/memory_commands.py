"""Comandos da etapa 4: memória."""

import argparse

from simulador_so.config import FitStrategy
from simulador_so.domain.errors import InvalidArgument
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.fs_commands import size_argument
from simulador_so.interfaces.cli.fs_renderer import plural, render_size
from simulador_so.interfaces.cli.memory_renderer import (
    render_layout,
    render_moves,
    render_region,
    render_segment,
)


def fit_argument(text: str) -> FitStrategy:
    try:
        return FitStrategy.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def _mem_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    return CommandResult.of(
        *render_layout(memory.layout()), "", *render_region(memory.reserved_report())
    )


def _configure_reserve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome", help="nome do segmento (ex.: o processo crítico)")
    parser.add_argument("tamanho", type=size_argument, help="ex.: 2KiB, 1536")
    parser.add_argument(
        "--fixed",
        action="store_true",
        help="segmento fixo: a compactação não o move",
    )


def _mem_reserve(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    segment = memory.reserve(args.nome, args.tamanho, fixed=args.fixed)
    report = memory.reserved_report()
    return CommandResult.of(
        f"segmento reservado ({report.fit.value}): {render_segment(segment)}",
        f"  livre na região: {render_size(report.total_free)}; maior intervalo "
        f"livre: {render_size(report.largest_free)}",
    )


def _configure_release(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome")


def _mem_release(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    segment = memory.release(args.nome)
    report = memory.reserved_report()
    return CommandResult.of(
        f"segmento liberado: {render_segment(segment)}",
        f"  livre na região: {render_size(report.total_free)} em "
        f"{plural(len(report.free), 'intervalo', 'intervalos')}; maior intervalo "
        f"livre: {render_size(report.largest_free)}",
    )


def _mem_compact(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    moves = memory.compact()
    return CommandResult.of(
        *render_moves(moves), *render_region(memory.reserved_report())
    )


def _configure_fit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("estrategia", type=fit_argument, help="first-fit ou best-fit")


def _mem_fit(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    context.simulator.memory.set_fit(args.estrategia)
    return CommandResult.of(
        f"estratégia da região reservada: {args.estrategia.value} "
        "(vale para as próximas reservas)"
    )


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.MEMORY
    for command in (
        Command(
            "mem_status", group, "mapa da RAM e estado da região reservada", _mem_status
        ),
        Command(
            "mem_reserve",
            group,
            "reserva um intervalo contíguo na região reservada",
            _mem_reserve,
            _configure_reserve,
        ),
        Command(
            "mem_release",
            group,
            "libera um segmento da região reservada",
            _mem_release,
            _configure_release,
        ),
        Command(
            "mem_compact",
            group,
            "compacta a região reservada (move só os realocáveis)",
            _mem_compact,
        ),
        Command(
            "mem_fit",
            group,
            "escolhe first-fit ou best-fit na região reservada",
            _mem_fit,
            _configure_fit,
        ),
    ):
        registry.register(command)
