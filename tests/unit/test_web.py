"""Versão web: a sessão usada pela página e o empacotamento do site."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from simulador_so.interfaces.web import WEB_PBKDF2_ITERATIONS, WebSession

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = ROOT / "tests" / "acceptance" / "scenarios"


def test_lines_run_like_the_interactive_shell() -> None:
    session = WebSession()
    assert session.prompt() == "root@simso:/> "
    assert session.run("mkdir /docs") == "diretório criado: /docs"
    assert session.run("cd /docs") == "diretório de trabalho: /docs"
    assert session.prompt() == "root@simso:/docs> "
    assert session.run("rmdir /").startswith("erro: ")
    assert session.run("") == ""


def test_echo_masks_passwords() -> None:
    assert WebSession.echo("login ana --password segredo12") == (
        "login ana --password ****"
    )


def test_login_without_password_explains_what_to_do() -> None:
    session = WebSession()
    session.run("user_add ana --password segredo12")
    assert session.run("login ana").startswith("erro: ")
    assert session.run("login ana --password segredo12").startswith(
        "autenticado como ana"
    )


def test_exit_starts_a_fresh_simulator() -> None:
    session = WebSession()
    session.run("mkdir /x")
    assert "simulador novo" in session.run("exit")
    assert session.run("cd /x").startswith("erro: não encontrado")


def test_web_uses_fewer_pbkdf2_iterations_but_the_same_algorithm() -> None:
    session = WebSession()
    config = session._shell._context.simulator.config.security
    assert config.pbkdf2_iterations == WEB_PBKDF2_ITERATIONS < 600_000


@pytest.mark.parametrize("path", sorted(SCENARIOS.glob("*.txt")), ids=lambda p: p.stem)
def test_every_scenario_runs_in_the_web_session(path: Path) -> None:
    output = WebSession().run_script(path.read_text(encoding="utf-8"))
    assert output.endswith("# cenário concluído; a sessão continua com este estado")


def test_scenario_restarts_from_a_clean_state() -> None:
    session = WebSession()
    session.run("mkdir /sobra")
    output = session.run_script("tree /")
    assert "sobra" not in output


def test_site_build_packages_code_scenarios_and_page(tmp_path: Path) -> None:
    sys.path.insert(0, str(ROOT / "web"))
    try:
        import build  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(ROOT / "web"))
    site = tmp_path / "site"
    build.build(site)
    page = (site / "index.html").read_text(encoding="utf-8")
    assert page.count("pyodide") > 1
    assert "__BUILD__" not in page  # versão do conteúdo no lugar do marcador
    listing = json.loads((site / "cenarios.json").read_text(encoding="utf-8"))
    assert {item["arquivo"] for item in listing} == {
        p.name for p in SCENARIOS.glob("*.txt")
    }
    with zipfile.ZipFile(site / "simulador_so.zip") as archive:
        names = archive.namelist()
    assert "simulador_so/interfaces/web.py" in names
    assert not any("__pycache__" in name for name in names)
    # o pacote roda a partir do zip, sem o src/ no caminho
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from simulador_so.interfaces.web import WebSession;"
        "print(WebSession().run('mkdir /ok'))"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(site / "simulador_so.zip")],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "diretório criado: /ok"
