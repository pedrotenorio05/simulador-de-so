"""Comandos da etapa 3: usuários, sessão, permissões e auditoria.

Senhas são passadas com ``--password`` (e ``--current``, para a senha atual).
Em sessão interativa, se a opção for omitida, a senha é pedida sem eco. O eco
de scripts mascara esses valores, e nenhum comando os imprime.
"""

import argparse

from simulador_so.domain.errors import InvalidArgument
from simulador_so.filesystem.models import NodeKind
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.fs_commands import positive_int_argument
from simulador_so.security.identity import UserInfo
from simulador_so.security.permissions import format_mode


def _password(context: CommandContext, given: str | None, prompt: str) -> str:
    if given is not None:
        return given
    if context.ask_secret is None:
        raise InvalidArgument("informe a senha com --password (modo não interativo)")
    return context.ask_secret(prompt)


def _names(text: str | None) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()] if text else []


def describe_user(info: UserInfo) -> str:
    groups = f"; grupos: {', '.join(info.groups)}" if info.groups else ""
    flags = [
        flag
        for flag, active in (
            ("administrador", info.is_admin),
            ("sem senha", not info.has_password),
            ("bloqueado", info.locked),
        )
        if active
    ]
    extra = f" [{', '.join(flags)}]" if flags else ""
    return f"{info.name} (uid {info.uid}, grupo {info.primary_group}{groups}){extra}"


# --- sessão ---------------------------------------------------------------------


def _configure_login(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("usuario")
    parser.add_argument("--password", help="senha (omita para digitá-la sem eco)")


def _login(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    password = _password(context, args.password, "senha: ")
    info = simulator.security.login(args.usuario, password)
    home = simulator.security.home_of(info.name)
    if home is not None:
        simulator.session.move_to(home)
    else:
        simulator.session.reset()
    return CommandResult.of(
        f"autenticado como {describe_user(info)}",
        f"diretório de trabalho: {simulator.session.cwd_path}",
    )


def _logout(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    security = context.simulator.security
    name = security.logout()
    context.simulator.session.reset()
    lines = [f"sessão de {name} encerrada; nenhum usuário autenticado"]
    if not security.admin_can_log_in():
        lines.append(
            "aviso: nenhuma conta administrativa tem senha; não será possível "
            "voltar como administrador nesta simulação (defina uma com passwd "
            "antes de sair)"
        )
    return CommandResult.of(*lines)


def _whoami(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.security.whoami()
    if info is None:
        return CommandResult.of("nenhum usuário autenticado")
    return CommandResult.of(describe_user(info))


# --- administração ------------------------------------------------------------


def _configure_user_add(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome")
    parser.add_argument("--password", help="senha inicial (omita para digitá-la)")
    parser.add_argument("--admin", action="store_true", help="inclui no grupo admin")
    parser.add_argument("--groups", help="grupos adicionais, separados por vírgula")
    parser.add_argument(
        "--home", action="store_true", help="cria /home/<nome> (modo 700)"
    )


def _user_add(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    password = _password(context, args.password, f"senha de {args.nome}: ")
    info = context.simulator.security.add_user(
        args.nome,
        password,
        admin=args.admin,
        groups=_names(args.groups),
        home=args.home,
    )
    lines = [f"usuário criado: {describe_user(info)}"]
    if args.home:
        lines.append(f"diretório pessoal: /home/{info.name} (dono {info.name}, 700)")
    return CommandResult.of(*lines)


def _configure_group_add(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome")
    parser.add_argument("--members", help="usuários membros, separados por vírgula")


def _group_add(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    group = context.simulator.security.add_group(args.nome, _names(args.members))
    identity = context.simulator.security.identity
    members = ", ".join(sorted(identity.user_name(uid) for uid in group.members))
    return CommandResult.of(
        f"grupo criado: {group.name} (gid {group.gid})"
        + (f"; membros: {members}" if members else "")
    )


def _configure_passwd(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("usuario", nargs="?", help="padrão: o usuário da sessão")
    parser.add_argument("--password", help="nova senha")
    parser.add_argument("--current", help="senha atual (ao trocar a própria)")


def _passwd(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    new = _password(context, args.password, "nova senha: ")
    name = context.simulator.security.passwd(args.usuario, new, args.current)
    return CommandResult.of(f"senha de {name} alterada")


def _configure_user_unlock(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("usuario")


def _user_unlock(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    context.simulator.security.unlock(args.usuario)
    return CommandResult.of(f"conta de {args.usuario} desbloqueada")


def _user_list(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    users = context.simulator.security.users()
    return CommandResult.of(*(describe_user(info) for info in users))


# --- permissões -------------------------------------------------------------------


def _configure_chmod(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("modo", help="em octal, ex.: 750")
    parser.add_argument("caminho")


def _chmod(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    previous, mode = simulator.security.chmod(
        args.caminho, args.modo, simulator.session.cwd
    )
    node = simulator.filesystem.resolve(args.caminho, simulator.session.cwd)
    directory = node.kind is NodeKind.DIRECTORY
    return CommandResult.of(
        f"permissões de {node.path}: "
        f"{format_mode(previous, directory=directory)} ({previous:03o}) → "
        f"{format_mode(mode, directory=directory)} ({mode:03o})"
    )


def _configure_chown(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("dono", help="usuario, usuario:grupo ou :grupo")
    parser.add_argument("caminho")


def _chown(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    owner, group = simulator.security.chown(
        args.caminho, args.dono, simulator.session.cwd
    )
    return CommandResult.of(f"dono de {args.caminho}: {owner}:{group}")


def _configure_audit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--last", type=positive_int_argument, help="só as N entradas mais recentes"
    )


def _audit_log(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    entries = context.simulator.security.audit_entries()
    if args.last:
        entries = entries[-args.last :]
    if not entries:
        return CommandResult.of("auditoria vazia")
    lines = []
    for entry in entries:
        detail = f" — {entry.detail}" if entry.detail else ""
        lines.append(
            f"#{entry.sequence} [{entry.time} ms] {entry.outcome.value.upper()}: "
            f"{entry.actor} → {entry.action} ({entry.target}){detail}"
        )
    return CommandResult.of(*lines)


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.SECURITY
    for command in (
        Command(
            "login", group, "autentica um usuário na sessão", _login, _configure_login
        ),
        Command("logout", group, "encerra a sessão do usuário atual", _logout),
        Command("whoami", group, "mostra o usuário da sessão", _whoami),
        Command(
            "passwd",
            group,
            "troca a senha (a própria ou, se admin, a de outro)",
            _passwd,
            _configure_passwd,
        ),
        Command(
            "user_add",
            group,
            "cria um usuário (exige administrador)",
            _user_add,
            _configure_user_add,
        ),
        Command(
            "user_unlock",
            group,
            "desbloqueia uma conta (exige administrador)",
            _user_unlock,
            _configure_user_unlock,
        ),
        Command("user_list", group, "lista usuários, grupos e situação", _user_list),
        Command(
            "group_add",
            group,
            "cria um grupo (exige administrador)",
            _group_add,
            _configure_group_add,
        ),
        Command(
            "chmod",
            group,
            "altera as permissões rwx (dono ou administrador)",
            _chmod,
            _configure_chmod,
        ),
        Command(
            "chown",
            group,
            "altera dono e grupo (exige administrador)",
            _chown,
            _configure_chown,
        ),
        Command(
            "audit_log",
            group,
            "mostra o log de auditoria (exige administrador)",
            _audit_log,
            _configure_audit,
        ),
    ):
        registry.register(command)
