"""Sessão para a versão web: o mesmo shell da CLI, uma linha por vez.

A página ``web/index.html`` roda o simulador no navegador com o Pyodide
(Python compilado para WebAssembly). Não há servidor: o código Python é o
mesmo do terminal, e esta classe só troca o ``input``/``print`` do modo
interativo por chamadas vindas do JavaScript.

Diferenças em relação ao terminal:

- não há leitura de senha sem eco: ``login`` e ``passwd`` precisam de
  ``--password`` (a página mascara o valor no eco);
- o PBKDF2 usa menos iterações (:data:`WEB_PBKDF2_ITERATIONS`), porque o
  WebAssembly é mais lento que o Python nativo; o algoritmo é o mesmo;
- ``exit`` reinicia a sessão com um simulador novo.
"""

import io

from simulador_so.app import build_simulator
from simulador_so.config import SecurityConfig, SimulatorConfig
from simulador_so.domain.errors import SimulatorError
from simulador_so.interfaces.cli.catalog import build_registry
from simulador_so.interfaces.cli.renderer import banner, redact_secrets, render_error
from simulador_so.interfaces.cli.shell import Shell

WEB_PBKDF2_ITERATIONS = 60_000
"""Um décimo do padrão: cada hash leva frações de segundo no navegador."""


class WebSession:
    """Estado de uma aba do navegador: um simulador e o seu shell."""

    def __init__(self, seed: int = 42) -> None:
        self._seed = seed
        self._registry = build_registry()
        self._out = io.StringIO()
        self.reset()

    def reset(self) -> str:
        """Descarta tudo e começa um simulador novo (mesma semente)."""
        config = SimulatorConfig(
            seed=self._seed,
            security=SecurityConfig(pbkdf2_iterations=WEB_PBKDF2_ITERATIONS),
        )
        self._shell = Shell(build_simulator(config), self._registry, self._out)
        return self.banner()

    @staticmethod
    def banner() -> str:
        return (
            f"{banner()}\nVersão web: o mesmo código Python, rodando no seu "
            "navegador (Pyodide).\nDigite 'help' para ver os comandos. Senhas: "
            "use --password (ex.: login alice --password segredo1)."
        )

    def prompt(self) -> str:
        return self._shell.prompt()

    @staticmethod
    def echo(line: str) -> str:
        """Linha digitada como deve aparecer no histórico (senhas mascaradas)."""
        return redact_secrets(line)

    def run(self, line: str) -> str:
        """Executa uma linha como no modo interativo e devolve a saída."""
        try:
            result = self._shell.execute(line)
        except SimulatorError as error:
            return render_error(error)
        if result.exit_requested:
            return "sessão encerrada; começando um simulador novo\n" + self.reset()
        return "\n".join(result.lines)

    def run_script(self, text: str, *, source: str = "cenário") -> str:
        """Roda um cenário num simulador novo, com eco, como ``--script``."""
        self.reset()
        self._out.seek(0)
        self._out.truncate()
        code = self._shell.run_script(text.splitlines(), source=source)
        output = self._out.getvalue().rstrip("\n")
        status = "concluído" if code == 0 else "interrompido por um erro"
        return f"{output}\n# cenário {status}; a sessão continua com este estado"
