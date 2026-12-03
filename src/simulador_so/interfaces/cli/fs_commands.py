"""Comandos da etapa 1: sistema de arquivos.

Os handlers convertem argumentos, chamam :class:`FileSystemService` com o
diretório de trabalho da sessão e formatam o resultado. Nenhuma regra do FS
é decidida aqui.
"""

import argparse

from simulador_so.config import AllocationMethod, FileSystemConfig
from simulador_so.domain.errors import ConfigurationError, InvalidArgument
from simulador_so.domain.units import format_bytes, parse_size
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.fs_renderer import (
    OwnerNames,
    render_compaction,
    render_created,
    render_file_contents,
    render_fs_status,
    render_stat,
    render_tree,
    render_written,
)


def size_argument(text: str) -> int:
    """Tipo ``argparse`` para tamanhos com unidade (``10KiB``, ``4096``)."""
    try:
        return parse_size(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def allocation_argument(text: str) -> AllocationMethod:
    """Tipo ``argparse`` para a estratégia: ``indexada`` ou ``contigua``."""
    try:
        return AllocationMethod.parse(text)
    except ConfigurationError as error:
        raise argparse.ArgumentTypeError(error.message) from None


def add_allocation_option(parser: argparse.ArgumentParser) -> None:
    default = FileSystemConfig().allocation
    parser.add_argument(
        "--allocation",
        type=allocation_argument,
        default=default,
        metavar="ESTRATÉGIA",
        help=f"indexada ou contigua (padrão: {default.value})",
    )


def positive_int_argument(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"inteiro inválido: {text!r}") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("deve ser maior que zero")
    return value


def non_negative_int_argument(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"inteiro inválido: {text!r}") from None
    if value < 0:
        raise argparse.ArgumentTypeError("não pode ser negativo")
    return value


def _path_argument(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument("caminho", help=help_text)


def _block_size(context: CommandContext) -> int:
    return context.simulator.filesystem.device.block_size


# --- mkdir / rmdir ------------------------------------------------------------


def _configure_mkdir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-p",
        "--parents",
        action="store_true",
        help="cria os diretórios ancestrais ausentes; não falha se já existir",
    )
    _path_argument(parser, "diretório a criar")


def _mkdir(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    result = simulator.filesystem.mkdir(
        args.caminho, cwd=simulator.session.cwd, parents=args.parents
    )
    if not result.created:
        return CommandResult.of(f"diretório já existe: {result.target.path}")
    return CommandResult.of(*(f"diretório criado: {path}" for path in result.created))


def _rmdir(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.rmdir(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(f"diretório removido: {info.path}")


# --- arquivos -----------------------------------------------------------------


def _configure_create(parser: argparse.ArgumentParser) -> None:
    _path_argument(parser, "arquivo a criar")
    parser.add_argument(
        "tamanho",
        type=size_argument,
        help="tamanho lógico: inteiro com B, KiB, MiB ou GiB (ex.: 10KiB)",
    )


def _create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.create(
        args.caminho, args.tamanho, cwd=simulator.session.cwd
    )
    return CommandResult.of(*render_created(info, _block_size(context)))


def _configure_write_file(parser: argparse.ArgumentParser) -> None:
    _path_argument(parser, "arquivo existente a sobrescrever")
    parser.add_argument(
        "texto", help="novo conteúdo, gravado em UTF-8 (use aspas se houver espaços)"
    )


def _write_file(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info, previous_size = simulator.filesystem.write_file(
        args.caminho, args.texto.encode("utf-8"), cwd=simulator.session.cwd
    )
    return CommandResult.of(*render_written(info, previous_size, _block_size(context)))


def _read_file(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.read_file(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(*render_file_contents(info, _block_size(context)))


def _stat(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.stat(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(*render_stat(info, _block_size(context), _names(context)))


def _delete(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.delete(args.caminho, cwd=simulator.session.cwd)
    freed = len(info.data_blocks) + len(info.overhead_blocks)
    return CommandResult.of(
        f"arquivo removido: {info.path} "
        f"({freed} {'bloco liberado' if freed == 1 else 'blocos liberados'})"
    )


def _configure_mv(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("origem", help="arquivo ou diretório a mover ou renomear")
    parser.add_argument(
        "destino", help="novo caminho, ou diretório existente para onde mover"
    )


def _mv(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    result = simulator.filesystem.move(
        args.origem, args.destino, cwd=simulator.session.cwd
    )
    kind = "diretório" if result.directory else "arquivo"
    return CommandResult.of(
        f"{kind} movido: {result.source} → {result.destination} "
        f"(mesmo inode {result.inode}; nenhum bloco de dados foi copiado)"
    )


# --- navegação e relatórios ---------------------------------------------------


def _configure_optional_path(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "caminho", nargs="?", default=".", help="padrão: diretório de trabalho"
    )


def _tree(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    entry = simulator.filesystem.tree(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(*render_tree(entry, _names(context) if args.long else None))


def _configure_tree(parser: argparse.ArgumentParser) -> None:
    _configure_optional_path(parser)
    parser.add_argument(
        "-l", dest="long", action="store_true", help="mostra modo, dono e grupo"
    )


def _names(context: CommandContext) -> OwnerNames:
    identity = context.simulator.security.identity

    def lookup(uid: int, gid: int) -> tuple[str, str]:
        return identity.user_name(uid), identity.group_name(gid)

    return lookup


def _configure_cd(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("caminho", nargs="?", default="/", help="padrão: /")


def _cd(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.session.change_directory(args.caminho)
    return CommandResult.of(f"diretório de trabalho: {info.path}")


def _pwd(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(context.simulator.session.cwd_path)


def _configure_fs_status(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-d",
        "--details",
        action="store_true",
        help="inclui o mapa de blocos, os proprietários e a alocação por arquivo",
    )


def _fs_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    filesystem = simulator.filesystem
    return CommandResult.of(
        *render_fs_status(
            filesystem.disk_report(),
            filesystem.status(),
            simulator.session.cwd_path,
            details=args.details,
        )
    )


def _configure_fs_format(parser: argparse.ArgumentParser) -> None:
    defaults = FileSystemConfig()
    parser.add_argument(
        "--block-size",
        type=size_argument,
        default=defaults.block_size,
        help=f"tamanho do bloco (padrão: {format_bytes(defaults.block_size)})",
    )
    parser.add_argument(
        "--blocks",
        type=positive_int_argument,
        default=defaults.total_blocks,
        help=f"total de blocos do disco (padrão: {defaults.total_blocks})",
    )
    parser.add_argument(
        "--reserved",
        type=positive_int_argument,
        default=defaults.reserved_blocks,
        help=f"blocos reservados a metadados (padrão: {defaults.reserved_blocks})",
    )
    add_allocation_option(parser)


def _fs_format(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    config = FileSystemConfig(
        block_size=args.block_size,
        total_blocks=args.blocks,
        reserved_blocks=args.reserved,
        allocation=args.allocation,
    )
    context.simulator.format_filesystem(config)
    return CommandResult.of(
        f"sistema de arquivos formatado com alocação {config.allocation.value}: "
        f"{config.total_blocks} blocos de "
        f"{format_bytes(config.block_size)} "
        f"= {format_bytes(config.capacity_bytes, exact=True)}, "
        f"{config.reserved_blocks} "
        f"{'reservado' if config.reserved_blocks == 1 else 'reservados'} a metadados; "
        "todo o conteúdo anterior foi apagado"
    )


def _fs_compact(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    result = context.simulator.filesystem.compact()
    return CommandResult.of(*render_compaction(result))


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.FILESYSTEM
    commands = [
        Command("mkdir", group, "cria um diretório", _mkdir, _configure_mkdir),
        Command(
            "rmdir",
            group,
            "remove um diretório vazio",
            _rmdir,
            lambda p: _path_argument(p, "diretório a remover"),
        ),
        Command(
            "create",
            group,
            "cria um arquivo sintético e aloca seus blocos",
            _create,
            _configure_create,
        ),
        Command(
            "write_file",
            group,
            "substitui o conteúdo de um arquivo existente",
            _write_file,
            _configure_write_file,
        ),
        Command(
            "read_file",
            group,
            "lê um arquivo a partir dos seus blocos",
            _read_file,
            lambda p: _path_argument(p, "arquivo a ler"),
        ),
        Command(
            "stat",
            group,
            "mostra metadados e blocos sem ler o conteúdo",
            _stat,
            lambda p: _path_argument(p, "arquivo ou diretório"),
        ),
        Command(
            "delete",
            group,
            "remove um arquivo e libera seus blocos",
            _delete,
            lambda p: _path_argument(p, "arquivo a remover"),
        ),
        Command(
            "mv",
            group,
            "renomeia ou move um arquivo ou diretório",
            _mv,
            _configure_mv,
        ),
        Command(
            "tree",
            group,
            "exibe a árvore ordenada, com tamanhos (-l: permissões)",
            _tree,
            _configure_tree,
        ),
        Command("cd", group, "muda o diretório de trabalho", _cd, _configure_cd),
        Command("pwd", group, "mostra o diretório de trabalho", _pwd),
        Command(
            "fs_status",
            group,
            "ocupação do disco, fragmentação e (com -d) mapa de blocos",
            _fs_status,
            _configure_fs_status,
        ),
        Command(
            "fs_compact",
            group,
            "compacta o disco na alocação contígua, unindo o espaço livre",
            _fs_compact,
        ),
        Command(
            "fs_format",
            group,
            "recria o FS vazio com nova geometria de disco (apaga tudo)",
            _fs_format,
            _configure_fs_format,
        ),
    ]
    for command in commands:
        registry.register(command)
