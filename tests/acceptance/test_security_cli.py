"""Etapa 3 pela CLI: sessão, permissões e o sigilo das senhas."""

import io

import pytest

from security_helpers import FAST_SECURITY
from simulador_so.app import build_simulator
from simulador_so.config import SimulatorConfig
from simulador_so.interfaces.cli.catalog import build_registry
from simulador_so.interfaces.cli.renderer import redact_secrets
from simulador_so.interfaces.cli.shell import EXIT_COMMAND_FAILED, EXIT_OK, Shell, main

SETUP = (
    "user_add alice --password segredo-alice --home",
    "user_add bob --password segredo-bob1 --home",
    "group_add dev --members alice,bob",
)


def run(*commands: str) -> tuple[int, str]:
    out = io.StringIO()
    argv: list[str] = []
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def fast_shell(out: io.StringIO, ask_secret: object | None = None) -> Shell:
    simulator = build_simulator(SimulatorConfig(seed=42, security=FAST_SECURITY))
    return Shell(simulator, build_registry(), out, ask_secret=ask_secret)  # type: ignore[arg-type]


def test_session_flow_and_denials() -> None:
    code, text = run(
        *SETUP,
        "login alice --password segredo-alice",
        "create nota.txt 10",
        "chmod 600 nota.txt",
        "login bob --password segredo-bob1",
        "!read_file /home/alice/nota.txt",
        "!user_add eve --password segredo-eve",
        "whoami",
    )
    assert code == EXIT_OK, text
    assert "diretório de trabalho: /home/alice" in text
    assert "-rw-r--r-- (644) → -rw------- (600)" in text
    assert "bob não tem permissão de execução (travessia) em /home/alice" in text
    assert "criar usuários exige privilégio administrativo" in text
    assert "bob (uid 1001, grupo bob; grupos: dev)" in text


def test_failed_login_message_is_generic_and_locks_after_three() -> None:
    code, text = run(
        *SETUP,
        "!login alice --password errada-errada",
        "!login fulano --password errada-errada",
        "!login alice --password errada-errada",
        "!login alice --password errada-errada",
        "!login alice --password segredo-alice",
        "user_unlock alice",
        "login alice --password segredo-alice",
    )
    assert code == EXIT_OK, text
    generic = "falha de autenticação: usuário ou senha inválidos, ou conta bloqueada"
    assert text.count(generic) == 5
    assert "conta bloqueada" not in text.replace(generic, "")
    assert "autenticado como alice" in text


def test_passwords_are_masked_in_the_script_echo(tmp_path: object) -> None:
    from pathlib import Path

    script = Path(str(tmp_path)) / "s.txt"
    script.write_text(
        "user_add alice --password segredo-alice\n"
        "login alice --password=segredo-alice\n"
        'passwd --current "segredo-alice" --password "nova senha longa"\n'
        "!login alice --password segredo-alice\n",
        encoding="utf-8",
    )
    out = io.StringIO()
    assert main(["--script", str(script)], out=out) == EXIT_OK, out.getvalue()
    text = out.getvalue()
    for secret in ("segredo-alice", "nova senha longa"):
        assert secret not in text
    assert "> user_add alice --password ****" in text
    assert "> login alice --password=****" in text
    assert "> passwd --current **** --password ****" in text


@pytest.mark.parametrize(
    ("line", "masked"),
    [
        ("login a --password x", "login a --password ****"),
        ("login a --password='a b'", "login a --password=****"),
        (
            "passwd --current 'a b' --password \"c d\"",
            "passwd --current **** --password ****",
        ),
        ("tree /", "tree /"),
    ],
)
def test_redact_secrets(line: str, masked: str) -> None:
    assert redact_secrets(line) == masked


def test_audit_log_never_shows_passwords() -> None:
    code, text = run(
        *SETUP,
        "!login alice --password tentativa-secreta",
        "audit_log",
    )
    assert code == EXIT_OK, text
    assert "NEGADO: alice → login (alice) — senha incorreta" in text
    for secret in ("tentativa-secreta", "segredo-alice", "segredo-bob1"):
        assert secret not in text


def test_interactive_password_prompt_has_no_echo() -> None:
    out = io.StringIO()
    asked: list[str] = []

    def ask_secret(prompt: str) -> str:
        asked.append(prompt)
        return "segredo-alice"

    shell = fast_shell(out, ask_secret)
    prompts: list[str] = []
    lines = iter(["user_add alice --home", "login alice", "pwd", "exit"])

    def read_line(prompt: str) -> str:
        prompts.append(prompt)
        return next(lines)

    assert shell.run_interactive(read_line=read_line) == EXIT_OK
    assert asked == ["senha de alice: ", "senha: "]
    assert prompts[-1] == "alice@simso:/home/alice> "
    assert "segredo-alice" not in out.getvalue()


def test_scripts_must_pass_the_password_explicitly() -> None:
    code, text = run("login root")
    assert code == EXIT_COMMAND_FAILED
    assert "informe a senha com --password" in text


def test_anonymous_session_is_blocked_and_warned() -> None:
    code, text = run("logout", "!tree /", "!cd /", "whoami")
    assert code == EXIT_OK, text
    assert "aviso: nenhuma conta administrativa tem senha" in text
    assert text.count("nenhum usuário autenticado na sessão (use login)") == 2
    assert text.rstrip().endswith("nenhum usuário autenticado")


def test_kernel_mode_cannot_be_selected_from_the_cli() -> None:
    registry = build_registry()
    names = {c.name for group in registry.by_group().values() for c in group}
    assert "login" in names
    assert not {name for name in names if "kernel" in name or "nucleo" in name}
    code, text = run("!login núcleo --password qualquer-coisa", "!sudo tree /")
    assert code == EXIT_OK, text


def test_alternate_paths_are_still_denied() -> None:
    """Caminhos relativos, ``..`` e redundâncias não contornam a checagem."""
    code, text = run(
        *SETUP,
        "login alice --password segredo-alice",
        "chmod 700 /home/alice",
        "create segredo.txt 1",
        "login bob --password segredo-bob1",
        "cd /home",
        "!read_file alice/segredo.txt",
        "!read_file ./alice/../alice/segredo.txt",
        "!read_file /home//alice/./segredo.txt",
        "!stat ../home/alice/segredo.txt",
        "!delete /home/bob/../alice/segredo.txt",
        "!tree alice",
    )
    assert code == EXIT_OK, text
    assert text.count("bob não tem permissão de execução (travessia)") == 5


def test_tree_long_shows_modes_and_owner_names() -> None:
    code, text = run(*SETUP, "mkdir /pub", "chmod 777 /pub", "tree -l /")
    assert code == EXIT_OK, text
    assert "drwx------ alice:alice alice/" in text
    assert "drwxrwxrwx root:root pub/" in text


def test_stat_shows_permissions_and_owner() -> None:
    code, text = run(
        *SETUP,
        "create /home/alice/a.txt 1",
        "chown alice:dev /home/alice/a.txt",
        "stat /home/alice/a.txt",
    )
    assert code == EXIT_OK, text
    assert "dono de /home/alice/a.txt: alice:dev" in text
    assert "permissões: -rw-r--r-- (644); dono: alice; grupo: dev" in text
