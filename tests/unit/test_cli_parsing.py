import argparse

import pytest

from simulador_so.interfaces.cli.catalog import build_registry
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandError,
    CommandGroup,
    CommandRegistry,
    CommandResult,
    UnknownCommand,
    translate_argparse_message,
)
from simulador_so.interfaces.cli.parser import parse_command_line


def _noop(context: object, args: argparse.Namespace) -> CommandResult:
    return CommandResult()


def _configure_echo(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("text")
    parser.add_argument("--times", type=int, default=1)


def _registry_with_echo() -> CommandRegistry:
    registry = build_registry()
    registry.register(
        Command(
            name="echo",
            group=CommandGroup.FILESYSTEM,
            summary="repete um texto",
            handler=_noop,
            configure=_configure_echo,
        )
    )
    return registry


def test_registry_rejects_duplicate_names_and_aliases() -> None:
    registry = CommandRegistry()
    registry.register(Command("a", CommandGroup.GENERAL, "x", _noop, aliases=("b",)))
    with pytest.raises(ValueError, match="duplicado"):
        registry.register(Command("b", CommandGroup.GENERAL, "y", _noop))
    with pytest.raises(ValueError, match="duplicado"):
        registry.register(
            Command("c", CommandGroup.GENERAL, "z", _noop, aliases=("a",))
        )
    assert [command.name for command in registry] == ["a"]


def test_registry_resolves_aliases() -> None:
    registry = build_registry()
    assert registry.get("quit") is registry.get("exit")


def test_unknown_command_raises() -> None:
    with pytest.raises(UnknownCommand, match="desconhecido"):
        build_registry().get("formatar_disco")


def test_groups_follow_stage_order_and_omit_empty_groups() -> None:
    grouped = _registry_with_echo().by_group()
    assert list(grouped) == [
        CommandGroup.GENERAL,
        CommandGroup.FILESYSTEM,
        CommandGroup.IO,
        CommandGroup.SECURITY,
        CommandGroup.MEMORY,
        CommandGroup.PROCESSES,
    ]
    assert [c.name for c in grouped[CommandGroup.GENERAL]] == [
        "exit",
        "help",
        "sim_status",
    ]


def test_blank_line_yields_nothing() -> None:
    assert parse_command_line(build_registry(), "   ") is None


def test_arguments_are_parsed_into_typed_values() -> None:
    parsed = parse_command_line(_registry_with_echo(), 'echo "olá mundo" --times 3')
    assert parsed is not None
    assert parsed.command.name == "echo"
    assert parsed.args.text == "olá mundo"
    assert parsed.args.times == 3


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("echo", "argumentos obrigatórios ausentes: text"),
        ("echo a b", "argumentos não reconhecidos: b"),
        ("echo a --times x", "argumento --times: valor inválido: 'x'"),
        ("echo a --times", "argumento --times: espera um valor"),
        ('echo "aberto', "linha de comando inválida"),
    ],
)
def test_malformed_lines_raise_command_error(line: str, message: str) -> None:
    with pytest.raises(CommandError, match=message):
        parse_command_line(_registry_with_echo(), line)


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_flag_is_routed_to_help_command(flag: str) -> None:
    parsed = parse_command_line(_registry_with_echo(), f"echo {flag}")
    assert parsed is not None
    assert parsed.command.name == "help"
    assert parsed.args.topic == "echo"


def test_untranslated_messages_pass_through() -> None:
    assert translate_argparse_message("algo inesperado") == "algo inesperado"
