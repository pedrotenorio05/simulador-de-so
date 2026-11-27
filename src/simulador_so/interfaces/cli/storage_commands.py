"""Comandos da etapa 2: RAID e SSD."""

import argparse

from simulador_so.domain.errors import InvalidArgument
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.fs_commands import positive_int_argument, size_argument
from simulador_so.interfaces.cli.storage_renderer import (
    render_array_state,
    render_raid_read,
    render_raid_status,
    render_raid_write,
    render_ssd_status,
    render_ssd_writes,
)
from simulador_so.io.raid import RaidLevel
from simulador_so.io.ssd import WearPolicy


def _level(text: str) -> RaidLevel:
    try:
        return RaidLevel.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def _policy(text: str) -> WearPolicy:
    try:
        return WearPolicy.parse(text)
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


# --- RAID ------------------------------------------------------------------------


def _configure_raid_create(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nivel", type=_level, help="0, 1 ou 5")
    parser.add_argument(
        "--disks", type=positive_int_argument, default=3, help="membros (padrão: 3)"
    )
    parser.add_argument(
        "--blocks",
        type=positive_int_argument,
        default=4,
        help="blocos (unidades) por disco (padrão: 4)",
    )
    parser.add_argument(
        "--block-size",
        type=size_argument,
        default=16,
        help="tamanho do bloco (padrão: 16B, para o conteúdo caber na tela)",
    )


def _raid_create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    array = context.simulator.storage.create_raid(
        args.nivel, args.disks, args.blocks, args.block_size
    )
    return CommandResult.of(*render_raid_status(array, details=False))


def _configure_block_text(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("bloco", type=_non_negative, help="bloco lógico do arranjo")
    parser.add_argument("texto", help="conteúdo, em UTF-8")


def _raid_write(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    storage = context.simulator.storage
    result = storage.raid_write(args.bloco, args.texto.encode("utf-8"))
    return CommandResult.of(*render_raid_write(storage.raid, result))


def _configure_block(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("bloco", type=_non_negative, help="bloco lógico do arranjo")


def _raid_read(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    storage = context.simulator.storage
    result = storage.raid_read(args.bloco)
    return CommandResult.of(*render_raid_read(storage.raid, result))


def _configure_disk(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("disco", type=_non_negative, help="número do membro")


def _raid_fail(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    storage = context.simulator.storage
    storage.raid_fail(args.disco)
    return CommandResult.of(
        f"disco {args.disco} falhou e perdeu seu conteúdo",
        render_array_state(storage.raid),
    )


def _raid_rebuild(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    storage = context.simulator.storage
    rows = storage.raid_rebuild(args.disco)
    how = (
        "copiadas de um espelho ativo"
        if storage.raid.level is RaidLevel.RAID1
        else "recalculadas por XOR dos outros discos"
    )
    return CommandResult.of(
        f"disco {args.disco} substituído e reconstruído: {rows} faixas {how}",
        render_array_state(storage.raid),
    )


def _configure_raid_status(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-d", "--details", action="store_true", help="mostra o conteúdo das unidades"
    )


def _raid_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    array = context.simulator.storage.raid
    return CommandResult.of(*render_raid_status(array, details=args.details))


# --- SSD -------------------------------------------------------------------------


def _configure_ssd_create(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--blocks", type=positive_int_argument, default=8)
    parser.add_argument(
        "--pages", type=positive_int_argument, default=4, help="páginas por bloco"
    )
    parser.add_argument("--page-size", type=size_argument, default=4096)
    parser.add_argument(
        "--policy",
        type=_policy,
        default=WearPolicy.NONE,
        help="none (sem nivelamento) ou leveling (com nivelamento)",
    )
    parser.add_argument(
        "--threshold",
        type=positive_int_argument,
        default=4,
        help="diferença de apagamentos que dispara o nivelamento estático",
    )
    parser.add_argument(
        "--endurance",
        type=positive_int_argument,
        default=1000,
        help="limite de ciclos de apagamento por bloco",
    )


def _ssd_create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    ssd = context.simulator.storage.create_ssd(
        args.blocks,
        args.pages,
        args.page_size,
        args.policy,
        threshold=args.threshold,
        endurance=args.endurance,
    )
    return CommandResult.of(*render_ssd_status(ssd.status()))


def _configure_ssd_write(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "paginas", type=_non_negative, nargs="+", help="páginas lógicas a gravar"
    )
    parser.add_argument(
        "--data", help="conteúdo (UTF-8); sem ele, a página é sintética"
    )
    parser.add_argument(
        "--repeat",
        type=positive_int_argument,
        default=1,
        help="repete a sequência de páginas N vezes",
    )


def _ssd_write(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    storage = context.simulator.storage
    data = args.data.encode("utf-8") if args.data is not None else None
    results = storage.ssd_write(args.paginas * args.repeat, data)
    return CommandResult.of(*render_ssd_writes(results, storage.ssd.status()))


def _configure_ssd_fill(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--hot",
        type=positive_int_argument,
        default=3,
        help="quantas páginas são regravadas (dados quentes)",
    )
    parser.add_argument(
        "--rewrites",
        type=positive_int_argument,
        default=400,
        help="quantas regravações, em rodízio entre as páginas quentes",
    )


def _ssd_workload(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    storage = context.simulator.storage
    ssd = storage.ssd
    if args.hot > ssd.logical_pages:
        raise InvalidArgument(
            f"--hot {args.hot} excede as {ssd.logical_pages} páginas lógicas"
        )
    cold = list(range(ssd.logical_pages))
    hot = [i % args.hot for i in range(args.rewrites)]
    results = storage.ssd_write(cold + hot)
    return CommandResult.of(
        f"carga quente/fria: {len(cold)} páginas gravadas uma vez, depois "
        f"{args.rewrites} regravações em rodízio nas páginas 0 a {args.hot - 1}",
        *render_ssd_writes(results, ssd.status())[1:],
    )


def _configure_ssd_read(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pagina", type=_non_negative, help="página lógica")


def _ssd_read(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    read = context.simulator.storage.ssd_read(args.pagina)
    if read.location is None:
        return CommandResult.of(f"página lógica {args.pagina}: nunca gravada")
    block, page = read.location
    content = "sintética (sem bytes)" if read.data is None else repr(read.data.decode())
    return CommandResult.of(
        f"página lógica {args.pagina} (bloco {block}, página {page}): {content}"
    )


def _ssd_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(*render_ssd_status(context.simulator.storage.ssd.status()))


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.IO
    for command in (
        Command(
            "raid_create",
            group,
            "cria um arranjo RAID 0, 1 ou 5 (substitui o anterior)",
            _raid_create,
            _configure_raid_create,
        ),
        Command(
            "raid_write",
            group,
            "grava um bloco lógico no arranjo e mostra as operações físicas",
            _raid_write,
            _configure_block_text,
        ),
        Command(
            "raid_read",
            group,
            "lê um bloco lógico, reconstruindo-o se preciso",
            _raid_read,
            _configure_block,
        ),
        Command(
            "raid_fail",
            group,
            "simula a falha de um disco do arranjo",
            _raid_fail,
            _configure_disk,
        ),
        Command(
            "raid_rebuild",
            group,
            "substitui um disco falho e reconstrói seu conteúdo",
            _raid_rebuild,
            _configure_disk,
        ),
        Command(
            "raid_status",
            group,
            "estado, discos e mapa de faixas do arranjo",
            _raid_status,
            _configure_raid_status,
        ),
        Command(
            "ssd_create",
            group,
            "cria um SSD simplificado (substitui o anterior)",
            _ssd_create,
            _configure_ssd_create,
        ),
        Command(
            "ssd_write",
            group,
            "grava páginas lógicas no SSD",
            _ssd_write,
            _configure_ssd_write,
        ),
        Command(
            "ssd_workload",
            group,
            "carga de teste: dados frios uma vez e dados quentes regravados",
            _ssd_workload,
            _configure_ssd_fill,
        ),
        Command(
            "ssd_read",
            group,
            "lê uma página lógica do SSD",
            _ssd_read,
            _configure_ssd_read,
        ),
        Command(
            "ssd_status",
            group,
            "desgaste por bloco, coletas e amplificação de escrita",
            _ssd_status,
        ),
    ):
        registry.register(command)
