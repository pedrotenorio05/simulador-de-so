"""Sessão da CLI: modo interativo, modo script e ponto de entrada ``main``.

O estado do simulador vive em memória durante a sessão. Por isso os comandos
são executados dentro de uma sessão (interativa, de um arquivo de script ou
via ``-c``), e não como invocações isoladas do programa.

Formato de script (também usado nos cenários de demonstração):

- um comando por linha; linhas vazias e linhas iniciadas por ``#`` são
  ignoradas;
- a execução para no primeiro erro inesperado (código de saída 1);
- uma linha iniciada por ``!`` declara que o comando **deve** falhar: o erro
  é exibido e a execução continua; se o comando tiver sucesso, o script é
  interrompido como falho. Isso permite demonstrar rejeições previstas.
"""

import contextlib
import getpass
import importlib
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TextIO

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import (
    FileSystemConfig,
    ProcessConfig,
    SimulatorConfig,
    paged_memory,
)
from simulador_so.domain.errors import SimulatorError
from simulador_so.interfaces.cli.catalog import build_registry
from simulador_so.interfaces.cli.commands import (
    CommandContext,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.parser import build_program_parser, parse_command_line
from simulador_so.interfaces.cli.renderer import banner, render_echo, render_error

EXIT_OK = 0
EXIT_COMMAND_FAILED = 1
EXIT_USAGE = 2

PROMPT_TEMPLATE = "{user}@simso:{cwd}> "
EXPECT_FAILURE_PREFIX = "!"


class Shell:
    """Executa linhas de comando contra um simulador e escreve a saída."""

    def __init__(
        self,
        simulator: Simulator,
        registry: CommandRegistry,
        out: TextIO,
        *,
        ask_secret: Callable[[str], str] | None = None,
    ) -> None:
        self._context = CommandContext(
            simulator=simulator, registry=registry, ask_secret=ask_secret
        )
        self._registry = registry
        self._out = out

    def prompt(self) -> str:
        """Prompt interativo, com o usuário e o diretório de trabalho atuais."""
        simulator = self._context.simulator
        return PROMPT_TEMPLATE.format(
            user=simulator.security.current_name(), cwd=simulator.session.cwd_path
        )

    def execute(self, line: str) -> CommandResult:
        """Interpreta e executa uma linha; erros previstos são propagados."""
        parsed = parse_command_line(self._registry, line)
        if parsed is None:
            return CommandResult()
        return parsed.command.handler(self._context, parsed.args)

    def run_interactive(self, read_line: Callable[[str], str] = input) -> int:
        self._emit(banner(), "Digite 'help' para ver os comandos e 'exit' para sair.")
        while True:
            try:
                line = read_line(self.prompt())
            except EOFError:
                self._emit("")
                return EXIT_OK
            except KeyboardInterrupt:
                self._emit("")
                continue
            try:
                result = self.execute(line)
            except SimulatorError as error:
                self._emit(render_error(error))
                continue
            self._emit(*result.lines)
            if result.exit_requested:
                return EXIT_OK

    def run_script(
        self, lines: Iterable[str], *, source: str = "script", echo: bool = True
    ) -> int:
        for number, raw_line in enumerate(lines, start=1):
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            expect_failure = line.startswith(EXPECT_FAILURE_PREFIX)
            command_line = line[1:].strip() if expect_failure else line
            if echo:
                self._emit(render_echo(line))
            try:
                result = self.execute(command_line)
            except SimulatorError as error:
                if expect_failure:
                    self._emit(f"{render_error(error)} (falha esperada)")
                    continue
                self._emit(
                    render_error(error), f"execução interrompida em {source}:{number}"
                )
                return EXIT_COMMAND_FAILED
            self._emit(*result.lines)
            if expect_failure:
                self._emit(
                    f"erro: o comando deveria ter falhado, mas teve sucesso "
                    f"({source}:{number})"
                )
                return EXIT_COMMAND_FAILED
            if result.exit_requested:
                return EXIT_OK
        return EXIT_OK

    def _emit(self, *lines: str) -> None:
        for line in lines:
            print(line, file=self._out)


def main(argv: Sequence[str] | None = None, *, out: TextIO | None = None) -> int:
    """Ponto de entrada da CLI. Devolve o código de saída do processo."""
    out = out if out is not None else sys.stdout
    registry = build_registry()
    args = build_program_parser(registry).parse_args(argv)
    try:
        config = SimulatorConfig(
            seed=args.seed,
            filesystem=FileSystemConfig(
                block_size=args.block_size,
                total_blocks=args.blocks,
                allocation=args.allocation,
            ),
            memory=paged_memory(args.page_size, args.frames, args.swap_slots),
            process=ProcessConfig(quantum=args.quantum),
        )
    except SimulatorError as error:
        print(f"simulador_so: {render_error(error)}", file=sys.stderr)
        return EXIT_USAGE
    simulator = build_simulator(config)
    interactive = not args.commands and not args.script
    shell = Shell(
        simulator,
        registry,
        out,
        ask_secret=getpass.getpass if interactive else None,
    )

    if args.commands:
        return shell.run_script(args.commands, source="-c", echo=False)
    if args.script:
        try:
            text = Path(args.script).read_text(encoding="utf-8")
        except OSError as error:
            print(
                f"erro: não foi possível ler o script {args.script!r}: "
                f"{error.strerror or error}",
                file=sys.stderr,
            )
            return EXIT_USAGE
        return shell.run_script(text.splitlines(), source=args.script)

    with contextlib.suppress(ImportError):
        importlib.import_module("readline")  # histórico e edição de linha, se houver
    return shell.run_interactive()
