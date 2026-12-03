"""Etapa 3 pela CLI: sessão, permissões e o sigilo das senhas."""

import io
from pathlib import Path

import pytest

from fs_helpers import snapshot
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


def test_passwords_are_masked_in_the_script_echo(tmp_path: Path) -> None:
    script = tmp_path / "s.txt"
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


# --- cenário da etapa 3: os 8 itens de §6.7 ----------------------------------------

SCENARIO = Path(__file__).parent / "scenarios" / "etapa3_seguranca.txt"
SCENARIO_PASSWORDS = (
    "senha-do-root",
    "segredo-alice",
    "segredo-bob1",
    "segredo-carol",
    "segredo-eve",
    "senha-errada",
    "qualquer-uma",
)


def run_scenario() -> str:
    out = io.StringIO()
    code = main(["--script", str(SCENARIO)], out=out)
    assert code == EXIT_OK, out.getvalue()
    return out.getvalue()


def section(output: str, command: str, occurrence: int = 0) -> str:
    after = output.split(f"> {command}\n")[occurrence + 1]
    return after.split("\n> ", 1)[0]


def test_security_scenario_covers_the_acceptance_items() -> None:
    output = run_scenario()
    # 1. senhas não aparecem
    for password in SCENARIO_PASSWORDS:
        assert password not in output
    # 2. login válido e inválido
    generic = "falha de autenticação: usuário ou senha inválidos, ou conta bloqueada"
    assert output.count(generic) == 2
    assert "autenticado como alice" in output
    # 3. operações administrativas negadas a usuários comuns
    for action in (
        "criar usuários",
        "alterar o dono de /home/carol",
        "consultar o estado do disco",
        "consultar a auditoria",
        "inspecionar blocos brutos",
        "executar o antivírus",
        "adulterar blocos do disco",
    ):
        assert f"{action} exige privilégio administrativo (falha esperada)" in output
    # 4. matriz rwx: dono escreve, grupo só lê, outros nem atravessam
    assert "Plano do projeto" in section(output, "read_file /projetos/plano.txt")
    assert "classe aplicada: grupo; modo -rw-r-----" in output
    assert "carol não tem permissão de execução (travessia) em /projetos" in output
    # 4. ACL: carol (de fora do grupo) lê pelo usuário nomeado, e a máscara
    #    corta a escrita
    assert "user:carol:rw-          #efetivo: r--" in output
    assert "drwxr-x---+ alice:dev /projetos" in output
    assert "Plano do projeto" in section(output, "read_file /projetos/plano.txt", 1)
    assert (
        "carol não tem permissão de escrita em /projetos/plano.txt (classe "
        "aplicada: usuário nomeado (ACL); modo -rw-r-----+; máscara r--)"
    ) in output
    assert "carol não pode alterar a ACL de /projetos/plano.txt" in output
    # 6. o texto do diário não fica em claro no disco
    assert "não aparece em nenhum bloco" in section(
        output, 'disk_search "combinacao do cofre"'
    )
    assert "aparece em claro nos blocos: 2" in section(
        output, 'disk_search "Plano do projeto"'
    )
    # 7. ciphertext adulterado é recusado
    assert "a etiqueta de autenticação do AES-GCM não confere" in output
    # 8. auditoria distingue os três tipos de alerta
    final = section(output, "antivirus_scan", 1)
    assert "4 alertas:" in final
    for expected in (
        "[corrupção acidental] /projetos/plano.txt — bloco 2",
        "[divergência do hash de referência] /home/alice/diario.txt — bloco 4",
        "[assinatura de amostra maliciosa (teste)] /amostra.txt — bloco 6",
        "[divergência do hash de referência] /relatorio.txt — bloco 8",
    ):
        assert expected in final
    assert "saldo 9999" in section(output, "read_file /relatorio.txt")


def test_security_scenario_is_reproducible() -> None:
    """Chaves e nonces são aleatórios, mas nada na saída depende deles."""
    assert run_scenario() == run_scenario()


def test_denied_commands_in_the_scenario_leave_the_disk_unchanged() -> None:
    """5. Repete a parte das negações e compara o disco antes e depois."""
    simulator = build_simulator(SimulatorConfig(seed=42, security=FAST_SECURITY))
    shell = Shell(simulator, build_registry(), io.StringIO())
    for line in (*SETUP, "login alice --password segredo-alice", "create a.txt 0"):
        shell.execute(line)
    shell.execute("write_file a.txt 'original'")
    shell.execute("chmod 600 a.txt")
    shell.execute("login bob --password segredo-bob1")
    fs = simulator.filesystem
    before = snapshot(fs)
    for line in (
        "write_file /home/alice/a.txt 'x'",
        "delete /home/alice/a.txt",
        "chmod 777 /home/alice/a.txt",
        "encrypt_file /home/alice/a.txt",
        "disk_tamper 2 x",
        "fs_format",
    ):
        with pytest.raises(Exception, match="permissão negada"):
            shell.execute(line)
    assert snapshot(fs) == before


def test_disk_inspect_shows_crc_and_hex_dump() -> None:
    code, text = run(
        "create /a.txt 0",
        "write_file /a.txt 'abc'",
        "disk_inspect 2",
        "disk_corrupt 2 --offset 1",
        "disk_inspect 2 --bytes 2",
        "disk_inspect 0",
    )
    assert code == EXIT_OK, text
    assert "bloco 2: dado, inode 2, 3 B válidos de 4096 B" in text
    assert "CRC32 gravado: 352441c2 — confere" in text
    assert "  0000  61 62 63" in text and "|abc|" in text
    assert "NÃO confere (bloco corrompido)" in text
    assert "… mais 1 B (use --bytes)" in text
    assert "bloco 0: metadado, —, 0 B válidos" in text


def test_encrypt_and_decrypt_through_the_cli() -> None:
    code, text = run(
        "create /a.txt 0",
        "write_file /a.txt 'texto secreto'",
        "encrypt_file /a.txt",
        "tree /",
        "decrypt_file /a.txt",
        "disk_search secreto",
        "!decrypt_file /a.txt",
    )
    assert code == EXIT_OK, text
    assert "13 B em claro → 41 B gravados" in text
    assert "a.txt (13 B) [cifrado]" in text
    assert "arquivo decifrado: /a.txt — 13 B em claro; chave descartada" in text
    assert "'secreto' aparece em claro nos blocos: 2" in text


@pytest.mark.parametrize(
    ("command", "message"),
    [
        ("disk_tamper 2 x --offset 99", "fora dos"),
        ("disk_tamper 2 --offset 99", "fora dos"),
        ("disk_corrupt 1", "não é um bloco de dados"),
        ("disk_corrupt -1", "não pode ser negativo"),
        ("disk_inspect 5000", "fora do disco"),
        ("disk_search ''", "texto não vazio"),
    ],
)
def test_raw_block_commands_validate_arguments(command: str, message: str) -> None:
    code, text = run("create /a.txt 0", "write_file /a.txt 'abc'", command)
    assert code != EXIT_OK
    assert message in text
