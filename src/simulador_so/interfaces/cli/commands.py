"""Comandos da CLI: tipos, registro e construção dos parsers de argumentos.

Um :class:`Command` descreve um comando (nome, grupo, ajuda, argumentos) e o
*handler* que o executa. O handler recebe argumentos já tipados pelo
``argparse`` e chama os serviços do simulador; ele não implementa regra de
negócio. Cada etapa registra seus comandos no catálogo
(:mod:`simulador_so.interfaces.cli.catalog`).
"""

import argparse
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, NoReturn

from simulador_so.app import Simulator
from simulador_so.domain.errors import SimulatorError


class CommandGroup(Enum):
    """Agrupamento de comandos exibido na ajuda, na ordem das etapas."""

    GENERAL = "Geral"
    FILESYSTEM = "Etapa 1 — Sistema de arquivos"
    IO = "Etapa 2 — Entrada/Saída"
    SECURITY = "Etapa 3 — Segurança e proteção"
    MEMORY = "Etapa 4 — Memória"
    PROCESSES = "Etapa 5 — Processos e concorrência"


class CommandError(SimulatorError):
    """Linha de comando malformada: argumentos ausentes, extras ou inválidos."""

    code = "comando_invalido"


class UnknownCommand(CommandError):
    """O nome digitado não corresponde a nenhum comando registrado."""

    code = "comando_desconhecido"


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Saída textual de um comando e se ele pediu o encerramento da sessão."""

    lines: tuple[str, ...] = ()
    exit_requested: bool = False

    @classmethod
    def of(cls, *lines: str) -> "CommandResult":
        return cls(lines=tuple(lines))


@dataclass(slots=True)
class CommandContext:
    """O que um handler pode acessar: o simulador, o registro de comandos e,
    em sessão interativa, uma forma de pedir um segredo sem eco na tela."""

    simulator: Simulator
    registry: "CommandRegistry"
    ask_secret: Callable[[str], str] | None = None


Handler = Callable[[CommandContext, argparse.Namespace], CommandResult]
ArgumentConfigurator = Callable[[argparse.ArgumentParser], None]


class PortugueseHelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Formatador que usa ``uso:`` no lugar do prefixo ``usage:`` do argparse."""

    def add_usage(
        self,
        usage: str | None,
        actions: Iterable[argparse.Action],
        groups: Iterable[Any],
        prefix: str | None = None,
    ) -> None:
        super().add_usage(
            usage, actions, groups, prefix="uso: " if prefix is None else prefix
        )


# O argparse não traz tradução para o português. Estas são as mensagens que
# um usuário encontra com frequência; as demais aparecem no original.
_ARGPARSE_MESSAGES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^unrecognized arguments: (.*)$"), r"argumentos não reconhecidos: \1"),
    (
        re.compile(r"^the following arguments are required: (.*)$"),
        r"argumentos obrigatórios ausentes: \1",
    ),
    (
        re.compile(r"^argument (\S+): expected one argument$"),
        r"argumento \1: espera um valor",
    ),
    (
        re.compile(r"^argument (\S+): invalid (\w+) value: (.*)$"),
        r"argumento \1: valor inválido: \3",
    ),
    (
        re.compile(r"^argument (\S+): invalid choice: (.*?) \(choose from (.*)\)$"),
        r"argumento \1: opção inválida: \2 (opções: \3)",
    ),
    (
        re.compile(r"^argument (\S+): not allowed with argument (\S+)$"),
        r"argumento \1: não pode ser usado junto com \2",
    ),
    (re.compile(r"^argument (\S+): (.*)$"), r"argumento \1: \2"),
)


def translate_argparse_message(message: str) -> str:
    for pattern, replacement in _ARGPARSE_MESSAGES:
        if pattern.match(message):
            return pattern.sub(replacement, message)
    return message


class _CommandArgumentParser(argparse.ArgumentParser):
    """``ArgumentParser`` que lança exceção em vez de encerrar o programa."""

    def error(self, message: str) -> NoReturn:
        raise CommandError(
            f"{self.prog}: {translate_argparse_message(message)}\n"
            f"{self.format_usage().strip()}"
        )

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        raise CommandError(message.strip() if message else f"{self.prog}: erro")


@dataclass(frozen=True, slots=True)
class Command:
    """Definição de um comando da CLI."""

    name: str
    group: CommandGroup
    summary: str
    handler: Handler
    configure: ArgumentConfigurator | None = None
    aliases: tuple[str, ...] = field(default=())

    def build_parser(self) -> argparse.ArgumentParser:
        """Parser de argumentos deste comando (sem ``-h``: a ajuda é ``help``)."""
        parser = _CommandArgumentParser(
            prog=self.name,
            description=self.summary,
            add_help=False,
            formatter_class=PortugueseHelpFormatter,
        )
        if self.configure is not None:
            self.configure(parser)
        return parser

    def usage(self) -> str:
        return self.build_parser().format_usage().strip().removeprefix("uso: ")


class CommandRegistry:
    """Conjunto de comandos disponíveis, indexados por nome e apelido."""

    def __init__(self) -> None:
        self._commands: list[Command] = []
        self._by_name: dict[str, Command] = {}

    def register(self, command: Command) -> Command:
        for name in (command.name, *command.aliases):
            if name in self._by_name:
                raise ValueError(f"comando duplicado: {name!r}")
        self._commands.append(command)
        for name in (command.name, *command.aliases):
            self._by_name[name] = command
        return command

    def get(self, name: str) -> Command:
        try:
            return self._by_name[name]
        except KeyError:
            raise UnknownCommand(
                f"comando desconhecido: {name!r} (digite 'help' para ver os comandos)"
            ) from None

    def __contains__(self, name: object) -> bool:
        return name in self._by_name

    def __iter__(self) -> Iterator[Command]:
        return iter(self._commands)

    def by_group(self) -> dict[CommandGroup, list[Command]]:
        """Comandos agrupados na ordem das etapas, omitindo grupos vazios."""
        grouped: dict[CommandGroup, list[Command]] = {}
        for group in CommandGroup:
            members = sorted(
                (c for c in self._commands if c.group is group), key=lambda c: c.name
            )
            if members:
                grouped[group] = members
        return grouped
