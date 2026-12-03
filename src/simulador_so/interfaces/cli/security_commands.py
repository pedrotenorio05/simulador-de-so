"""Comandos da etapa 3: usuários, sessão, permissões e auditoria.

Senhas são passadas com ``--password`` (e ``--current``, para a senha atual).
Em sessão interativa, se a opção for omitida, a senha é pedida sem eco. O eco
de scripts mascara esses valores, e nenhum comando os imprime.
"""

import argparse

from simulador_so.domain.errors import InvalidArgument
from simulador_so.filesystem.models import NodeKind
from simulador_so.filesystem.service import FileInfo
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.fs_commands import (
    non_negative_int_argument,
    positive_int_argument,
)
from simulador_so.interfaces.cli.fs_renderer import block_ranges, plural, render_size
from simulador_so.security.identity import UserInfo
from simulador_so.security.permissions import format_bits, format_mode
from simulador_so.security.service import AclListing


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


def _configure_setfacl(parser: argparse.ArgumentParser) -> None:
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "-m",
        dest="definir",
        metavar="ENTRADA",
        help="define u:usuário:rwx, g:grupo:rwx ou a máscara m::rwx",
    )
    action.add_argument(
        "-x", dest="remover", metavar="ENTRADA", help="remove u:usuário ou g:grupo"
    )
    action.add_argument(
        "-b", dest="apagar", action="store_true", help="apaga a ACL inteira"
    )
    parser.add_argument("caminho")


def _setfacl(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    security, cwd = simulator.security, simulator.session.cwd
    if args.definir is not None:
        listing = security.setfacl(args.caminho, args.definir, cwd)
    elif args.remover is not None:
        listing = security.setfacl_remove(args.caminho, args.remover, cwd)
    else:
        listing = security.setfacl_clear(args.caminho, cwd)
    return CommandResult.of(*render_acl(listing))


def _configure_getfacl(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("caminho")


def _getfacl(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    listing = simulator.security.getfacl(args.caminho, simulator.session.cwd)
    return CommandResult.of(*render_acl(listing))


def render_acl(listing: AclListing) -> list[str]:
    """Formato do ``getfacl``, com o efetivo quando a máscara corta bits."""
    mode = listing.mode
    lines = [
        f"# arquivo: {listing.path}",
        f"# dono: {listing.owner}",
        f"# grupo: {listing.group}",
        f"user::{format_bits(mode >> 6 & 7)}",
    ]

    def entry(label: str, bits: int) -> str:
        text = f"{label}:{format_bits(bits)}"
        if listing.extended and bits & ~listing.mask & 7:
            text = f"{text:<24}#efetivo: {format_bits(bits & listing.mask)}"
        return text

    lines += [entry(f"user:{name}", bits) for name, bits in listing.users]
    lines.append(entry("group:", mode >> 3 & 7))
    lines += [entry(f"group:{name}", bits) for name, bits in listing.groups]
    if listing.extended:
        lines.append(f"mask::{format_bits(listing.mask)}")
    lines.append(f"other::{format_bits(mode & 7)}")
    if not listing.extended:
        lines.append("(sem ACL: valem só os bits rwx)")
    return lines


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
            "setfacl",
            group,
            "define ou remove entradas da ACL (usuários e grupos nomeados)",
            _setfacl,
            _configure_setfacl,
        ),
        Command(
            "getfacl",
            group,
            "mostra a ACL: dono, grupo, entradas nomeadas, máscara e outros",
            _getfacl,
            _configure_getfacl,
        ),
        Command(
            "chown",
            group,
            "altera o dono (admin) ou o grupo (dono, para um grupo seu)",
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


# --- criptografia, blocos brutos e antivírus ----------------------------------

DUMP_WIDTH = 16


def _path_only(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("caminho")


def _block_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("bloco", type=non_negative_int_argument)


def _encryption_line(info: FileInfo) -> str:
    return (
        f"{info.path}: {render_size(info.size)} em claro → "
        f"{info.stored_size} B gravados (nonce de 12 B + ciphertext + etiqueta "
        f"de 16 B); blocos de dados: {block_ranges(info.data_blocks) or 'nenhum'}"
    )


def _encrypt_file(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.security.encrypt_file(args.caminho, simulator.session.cwd)
    return CommandResult.of(
        "arquivo cifrado com AES-256-GCM (chave própria, guardada fora do disco)",
        f"  {_encryption_line(info)}",
    )


def _decrypt_file(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    info = simulator.security.decrypt_file(args.caminho, simulator.session.cwd)
    return CommandResult.of(
        f"arquivo decifrado: {info.path} — {render_size(info.size)} em claro; "
        "chave descartada",
        f"  blocos de dados: {block_ranges(info.data_blocks) or 'nenhum'}",
    )


def _configure_inspect(parser: argparse.ArgumentParser) -> None:
    _block_argument(parser)
    parser.add_argument(
        "--bytes",
        type=positive_int_argument,
        default=64,
        help="quantos bytes mostrar (padrão: 64)",
    )


def hex_dump(data: bytes) -> list[str]:
    lines = []
    for start in range(0, len(data), DUMP_WIDTH):
        chunk = data[start : start + DUMP_WIDTH]
        hexes = " ".join(f"{byte:02x}" for byte in chunk)
        text = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in chunk)
        lines.append(f"  {start:04x}  {hexes:<{DUMP_WIDTH * 3 - 1}}  |{text}|")
    return lines


def _disk_inspect(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    block = simulator.security.inspect_block(args.bloco)
    owner = "—" if block.owner is None else f"inode {block.owner}"
    lines = [
        f"bloco {block.index}: {block.kind.value}, {owner}, "
        f"{block.used_bytes} B válidos de {block.capacity} B"
    ]
    if block.data is None:
        lines.append("  sem bytes armazenados (livre, reservado ou sintético)")
        return CommandResult.of(*lines)
    status = "confere" if block.checksum_ok else "NÃO confere (bloco corrompido)"
    lines.append(f"  CRC32 gravado: {block.checksum or 0:08x} — {status}")
    shown = block.data[: args.bytes]
    lines.extend(hex_dump(shown))
    if len(block.data) > len(shown):
        lines.append(f"  … mais {len(block.data) - len(shown)} B (use --bytes)")
    return CommandResult.of(*lines)


def _disk_search(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    found = context.simulator.security.search_blocks(args.texto)
    if not found:
        return CommandResult.of(f"{args.texto!r} não aparece em nenhum bloco do disco")
    return CommandResult.of(
        f"{args.texto!r} aparece em claro nos blocos: {block_ranges(found)}"
    )


def _configure_corrupt(parser: argparse.ArgumentParser) -> None:
    _block_argument(parser)
    parser.add_argument(
        "--offset", type=non_negative_int_argument, default=0, help="byte (padrão: 0)"
    )


def _disk_corrupt(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    block = context.simulator.security.corrupt_block(args.bloco, args.offset)
    return CommandResult.of(
        f"bloco {block.index}: bit invertido no byte {args.offset}, sem atualizar o "
        "CRC32 (simula corrupção acidental)"
    )


def _configure_tamper(parser: argparse.ArgumentParser) -> None:
    _block_argument(parser)
    parser.add_argument(
        "texto",
        nargs="?",
        help="bytes a gravar (UTF-8), sem mudar o tamanho; omitido, inverte os "
        "bits do byte em --offset",
    )
    parser.add_argument(
        "--offset", type=non_negative_int_argument, default=0, help="byte (padrão: 0)"
    )


def _disk_tamper(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    block = context.simulator.security.tamper_block(args.bloco, args.offset, args.texto)
    if args.texto is None:
        change = f"bits do byte {args.offset} invertidos"
    else:
        size = len(args.texto.encode("utf-8"))
        change = f"{size} B sobrescritos a partir do byte {args.offset}"
    return CommandResult.of(
        f"bloco {block.index}: {change} e CRC32 recalculado (simula adulteração "
        "por fora do sistema de arquivos)"
    )


def _antivirus_scan(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    report = context.simulator.security.antivirus_scan()
    lines = [
        f"varredura concluída: {plural(report.files_scanned, 'arquivo', 'arquivos')}, "
        f"{plural(report.blocks_checked, 'bloco verificado', 'blocos verificados')}"
    ]
    if report.clean:
        lines.append("nenhum alerta: CRCs, hashes de referência e assinaturas conferem")
        return CommandResult.of(*lines)
    lines.append(f"{plural(len(report.alerts), 'alerta', 'alertas')}:")
    for number, alert in enumerate(report.alerts, start=1):
        lines.extend(
            [
                f"  {number}. [{alert.kind.value}] {alert.path} — "
                f"{'bloco' if len(alert.blocks) == 1 else 'blocos'} "
                f"{block_ranges(alert.blocks)}",
                f"     {alert.detail}",
                f"     ação recomendada: {alert.action}",
            ]
        )
    return CommandResult.of(*lines)


def register_protection(registry: CommandRegistry) -> None:
    group = CommandGroup.SECURITY
    for command in (
        Command(
            "encrypt_file",
            group,
            "cifra o arquivo com AES-GCM (dono ou admin)",
            _encrypt_file,
            _path_only,
        ),
        Command(
            "decrypt_file",
            group,
            "volta a guardar o arquivo em claro (dono ou admin)",
            _decrypt_file,
            _path_only,
        ),
        Command(
            "disk_inspect",
            group,
            "mostra os bytes brutos de um bloco (admin)",
            _disk_inspect,
            _configure_inspect,
        ),
        Command(
            "disk_search",
            group,
            "procura um texto em claro nos blocos (admin)",
            _disk_search,
            _add_text,
        ),
        Command(
            "disk_corrupt",
            group,
            "inverte um bit de um bloco, sem CRC (admin)",
            _disk_corrupt,
            _configure_corrupt,
        ),
        Command(
            "disk_tamper",
            group,
            "sobrescreve bytes e recalcula o CRC (admin)",
            _disk_tamper,
            _configure_tamper,
        ),
        Command(
            "antivirus_scan",
            group,
            "verifica CRC, hashes e assinaturas (admin)",
            _antivirus_scan,
        ),
    ):
        registry.register(command)


def _add_text(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("texto")
