"""Comandos da etapa 2: entrada/saída e escalonamento de disco."""

import argparse

from simulador_so.domain.errors import InvalidArgument
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.io_renderer import (
    describe_request,
    render_comparison,
    render_disk_status,
    render_schedule,
)
from simulador_so.io.models import Direction, Operation, SchedulingAlgorithm


def _algorithm(text: str) -> SchedulingAlgorithm:
    try:
        return SchedulingAlgorithm.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def _direction(text: str) -> Direction:
    try:
        return Direction.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def _non_negative(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"inteiro inválido: {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError("não pode ser negativo")
    return value


def _add_head_options(parser: argparse.ArgumentParser, *, persistent: bool) -> None:
    effect = "reposiciona a cabeça antes" if persistent else "simula a cabeça"
    parser.add_argument(
        "--head", type=_non_negative, metavar="TRILHA", help=f"{effect} nesta trilha"
    )
    parser.add_argument(
        "--direction",
        type=_direction,
        metavar="SENTIDO",
        help="up (crescente) ou down (decrescente)",
    )


# --- io_submit -------------------------------------------------------------------


def _configure_submit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "operacao", choices=["read", "write"], help="read (leitura) ou write (gravação)"
    )
    parser.add_argument(
        "posicoes", type=_non_negative, nargs="+", help="trilhas (ou blocos, com -b)"
    )
    parser.add_argument(
        "-b",
        "--blocks",
        action="store_true",
        help="as posições são blocos do FS, convertidos em trilhas",
    )


def _submit(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    io = context.simulator.io
    operation = Operation.READ if args.operacao == "read" else Operation.WRITE
    # Valida todas as posições antes de enfileirar qualquer uma.
    for position in args.posicoes:
        if args.blocks:
            io.track_of_block(position)
        else:
            io.disk.validate_track(position)
    submitted = [
        io.submit(operation, block=p) if args.blocks else io.submit(operation, track=p)
        for p in args.posicoes
    ]
    noun = (
        "requisição enfileirada" if len(submitted) == 1 else "requisições enfileiradas"
    )
    return CommandResult.of(
        f"{len(submitted)} {noun} (fila: {len(io.pending)})",
        *(f"  {describe_request(request)}" for request in submitted),
    )


# --- io_schedule / io_compare ----------------------------------------------------


def _configure_schedule(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-a",
        "--algorithm",
        type=_algorithm,
        metavar="ALGORITMO",
        help="fcfs, sstf, scan ou cscan (padrão: o da configuração)",
    )
    _add_head_options(parser, persistent=True)


def _schedule(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    result = context.simulator.io.schedule(
        args.algorithm, head=args.head, direction=args.direction
    )
    return CommandResult.of(*render_schedule(result))


def _configure_compare(parser: argparse.ArgumentParser) -> None:
    _add_head_options(parser, persistent=False)


def _compare(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    results = context.simulator.io.compare(head=args.head, direction=args.direction)
    return CommandResult.of(*render_comparison(results))


# --- estado ------------------------------------------------------------------------


def _disk_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(*render_disk_status(context.simulator.io.status()))


def _clear(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    discarded = context.simulator.io.clear()
    return CommandResult.of(
        f"fila esvaziada: {discarded} "
        f"{'requisição descartada' if discarded == 1 else 'requisições descartadas'}"
    )


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.IO
    for command in (
        Command(
            "io_submit",
            group,
            "enfileira requisições de leitura/gravação por trilha ou bloco",
            _submit,
            _configure_submit,
        ),
        Command(
            "io_schedule",
            group,
            "atende a fila com um escalonador e mostra cada movimento",
            _schedule,
            _configure_schedule,
        ),
        Command(
            "io_compare",
            group,
            "compara FCFS, SSTF, SCAN e C-SCAN na fila atual, sem atendê-la",
            _compare,
            _configure_compare,
        ),
        Command(
            "disk_status",
            group,
            "mostra o HDD, a cabeça, a fila e o total percorrido",
            _disk_status,
        ),
        Command("io_clear", group, "descarta a fila sem atendê-la", _clear),
    ):
        registry.register(command)
