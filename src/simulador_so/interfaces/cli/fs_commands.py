"""Comandos da etapa 1: sistema de arquivos.

Os handlers convertem argumentos, chamam :class:`FileSystemService` com o
diretório de trabalho da sessão e formatam o resultado. Nenhuma regra do FS
é decidida aqui.
"""

import argparse

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.units import parse_size
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.renderer import (
    render_file_contents,
    render_fs_status,
    render_size,
    render_tree,
)


def _size(text: str) -> int:
    try:
        return parse_size(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def _path_argument(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument("caminho", help=help_text)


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
        type=_size,
        help="tamanho lógico: inteiro com B, KiB, MiB ou GiB (ex.: 10KiB)",
    )


def _create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.create(
        args.caminho, args.tamanho, cwd=simulator.session.cwd
    )
    return CommandResult.of(
        f"arquivo criado: {info.path} — {render_size(info.size)}, "
        f"conteúdo {info.content_mode.value}"
    )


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
    return CommandResult.of(
        f"arquivo gravado: {info.path} — {render_size(info.size)} "
        f"(antes: {render_size(previous_size)})"
    )


def _read_file(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.read_file(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(*render_file_contents(info))


def _delete(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.filesystem.delete(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(f"arquivo removido: {info.path}")


# --- navegação e relatórios ---------------------------------------------------


def _configure_optional_path(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "caminho", nargs="?", default=".", help="padrão: diretório de trabalho"
    )


def _tree(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    entry = simulator.filesystem.tree(args.caminho, cwd=simulator.session.cwd)
    return CommandResult.of(*render_tree(entry))


def _configure_cd(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("caminho", nargs="?", default="/", help="padrão: /")


def _cd(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.session.change_directory(args.caminho)
    return CommandResult.of(f"diretório de trabalho: {info.path}")


def _pwd(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(context.simulator.session.cwd_path)


def _fs_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    return CommandResult.of(
        *render_fs_status(simulator.filesystem.status(), simulator.session.cwd_path)
    )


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
            "cria um arquivo sintético com o tamanho lógico informado",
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
            "mostra tamanho e conteúdo de um arquivo",
            _read_file,
            lambda p: _path_argument(p, "arquivo a ler"),
        ),
        Command(
            "delete",
            group,
            "remove um arquivo",
            _delete,
            lambda p: _path_argument(p, "arquivo a remover"),
        ),
        Command(
            "tree",
            group,
            "exibe a árvore ordenada, com tamanhos",
            _tree,
            _configure_optional_path,
        ),
        Command("cd", group, "muda o diretório de trabalho", _cd, _configure_cd),
        Command("pwd", group, "mostra o diretório de trabalho", _pwd),
        Command(
            "fs_status",
            group,
            "resume diretórios, arquivos e tamanhos",
            _fs_status,
        ),
    ]
    for command in commands:
        registry.register(command)
