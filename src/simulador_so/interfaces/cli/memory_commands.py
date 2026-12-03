"""Comandos da etapa 4: memória."""

import argparse

from simulador_so.config import FitStrategy
from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.units import parse_size
from simulador_so.interfaces.cli.commands import (
    Command,
    CommandContext,
    CommandGroup,
    CommandRegistry,
    CommandResult,
)
from simulador_so.interfaces.cli.fs_commands import positive_int_argument, size_argument
from simulador_so.interfaces.cli.fs_renderer import percent, plural, render_size
from simulador_so.interfaces.cli.memory_renderer import (
    address,
    describe_access,
    render_counters,
    render_fragmentation,
    render_frames,
    render_layout,
    render_moves,
    render_page_table,
    render_region,
    render_segment,
    render_space_created,
    render_translation,
)
from simulador_so.memory.paging import ReplacementPolicy
from simulador_so.memory.segmentation import SegmentEntry, SegmentSpec


def fit_argument(text: str) -> FitStrategy:
    try:
        return FitStrategy.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def address_argument(text: str) -> int:
    """Endereço lógico: decimal (``8200``), hexadecimal (``0x2008``) ou com
    unidade (``8KiB``)."""
    try:
        value = int(text, 0)
    except ValueError:
        try:
            value = parse_size(text)
        except InvalidArgument:
            raise argparse.ArgumentTypeError(
                f"endereço inválido: {text!r} (ex.: 8200, 0x2008, 8KiB)"
            ) from None
    if value < 0:
        raise argparse.ArgumentTypeError("endereço não pode ser negativo")
    return value


def reference_argument(text: str) -> tuple[int, bool]:
    """Referência a página: ``3`` (leitura) ou ``3w`` (escrita)."""
    write = text.lower().endswith("w")
    number = text[:-1] if write else text
    if not number.isdigit():
        raise argparse.ArgumentTypeError(
            f"referência inválida: {text!r} (número da página; w para escrita)"
        )
    return int(number), write


def policy_argument(text: str) -> ReplacementPolicy:
    try:
        return ReplacementPolicy.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def _mem_status(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    paging = memory.paging
    used, total = paging.swap_usage()
    frames = paging.frames()
    busy = sum(1 for frame in frames if frame.pid is not None)
    return CommandResult.of(
        *render_layout(memory.layout()),
        "",
        *render_region(memory.reserved_report()),
        "",
        f"região paginada ({paging.policy.value}): {busy} de {len(frames)} molduras "
        f"ocupadas; {plural(len(paging.pids()), 'processo', 'processos')}; swap: "
        f"{used} de {total} slots",
        render_counters("total", paging.totals),
    )


def _configure_reserve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome", help="nome do segmento (ex.: o processo crítico)")
    parser.add_argument("tamanho", type=size_argument, help="ex.: 2KiB, 1536")
    parser.add_argument(
        "--fixed",
        action="store_true",
        help="segmento fixo: a compactação não o move",
    )


def _mem_reserve(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    segment = memory.reserve(args.nome, args.tamanho, fixed=args.fixed)
    report = memory.reserved_report()
    return CommandResult.of(
        f"segmento reservado ({report.fit.value}): {render_segment(segment)}",
        f"  livre na região: {render_size(report.total_free)}; maior intervalo "
        f"livre: {render_size(report.largest_free)}",
    )


# --- segmentação ------------------------------------------------------------------


def parse_segment_specs(text: str) -> tuple[SegmentSpec, ...]:
    """``"código:1KiB:ro dados:2KiB pilha:512"`` → especificações."""
    specs = []
    for item in text.replace(",", " ").split():
        parts = item.split(":")
        if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] != "ro"):
            raise InvalidArgument(
                f"segmento inválido: {item!r} (use nome:tamanho ou nome:tamanho:ro)"
            )
        specs.append(SegmentSpec(parts[0], parse_size(parts[1]), len(parts) == 3))
    if not specs:
        raise InvalidArgument("informe ao menos um segmento (nome:tamanho)")
    return tuple(specs)


def segments_argument(text: str) -> tuple[SegmentSpec, ...]:
    try:
        return parse_segment_specs(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


def render_segment_table(owner: str, table: tuple[SegmentEntry, ...]) -> list[str]:
    lines = [
        f"tabela de segmentos de {owner}:",
        "   nº  nome          base     limite  proteção  físico",
    ]
    for e in table:
        protection = "r-" if e.read_only else "rw"
        lines.append(
            f"  {e.number:>3}  {e.name:<12}  {address(e.base)}  {e.limit:>6}  "
            f"{protection:<8}  {address(e.base)}–{address(e.end - 1)}"
        )
    lines.append(
        "endereço lógico = (segmento, deslocamento); físico = base + deslocamento, "
        "se deslocamento < limite"
    )
    return lines


def _configure_seg_create(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("dono", help="nome do dono da tabela (ex.: rt)")
    parser.add_argument(
        "segmentos",
        nargs="+",
        type=segments_argument,
        help="nome:tamanho[:ro], ex.: código:1KiB:ro dados:2KiB pilha:512",
    )


def _mem_seg_create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    specs = tuple(spec for group in args.segmentos for spec in group)
    table = context.simulator.memory.segmentation.create(args.dono, specs)
    return CommandResult.of(*render_segment_table(args.dono, table))


def _configure_seg_owner(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("dono", help="dono da tabela (P<pid> para processos)")


def _mem_seg_table(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    table = context.simulator.memory.segmentation.table(args.dono)
    return CommandResult.of(*render_segment_table(args.dono, table))


def _mem_seg_free(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    table = context.simulator.memory.segmentation.destroy(args.dono)
    return CommandResult.of(
        f"tabela de segmentos de {args.dono} liberada "
        f"({plural(len(table), 'segmento', 'segmentos')})"
    )


def _configure_seg_access(parser: argparse.ArgumentParser) -> None:
    _configure_seg_owner(parser)
    parser.add_argument("segmento", help="número ou nome do segmento")
    parser.add_argument(
        "deslocamento", type=address_argument, help="dentro do segmento, ex.: 100"
    )
    parser.add_argument("--write", action="store_true", help="acesso de escrita")


def _mem_seg_access(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    t = context.simulator.memory.segmentation.translate(
        args.dono, args.segmento, args.deslocamento, write=args.write
    )
    e = t.entry
    kind = "escrita" if t.write else "leitura"
    return CommandResult.of(
        f"{t.owner}: ({e.number} {e.name}, {t.offset}) [{kind}] → "
        f"base {address(e.base)} + {t.offset} = {address(t.physical)} "
        f"(limite {e.limit}: ok)"
    )


def _configure_release(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome")


def _mem_release(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    segment = memory.release(args.nome)
    report = memory.reserved_report()
    return CommandResult.of(
        f"segmento liberado: {render_segment(segment)}",
        f"  livre na região: {render_size(report.total_free)} em "
        f"{plural(len(report.free), 'intervalo', 'intervalos')}; maior intervalo "
        f"livre: {render_size(report.largest_free)}",
    )


def _mem_compact(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    moves = memory.compact()
    return CommandResult.of(
        *render_moves(moves), *render_region(memory.reserved_report())
    )


def _configure_fit(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("estrategia", type=fit_argument, help="first-fit ou best-fit")


def _mem_fit(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    context.simulator.memory.set_fit(args.estrategia)
    return CommandResult.of(
        f"estratégia da região reservada: {args.estrategia.value} "
        "(vale para as próximas reservas)"
    )


# --- paginação ----------------------------------------------------------------


def _pid_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pid", type=positive_int_argument)


def _configure_create(parser: argparse.ArgumentParser) -> None:
    _pid_argument(parser)
    parser.add_argument("tamanho", type=size_argument, help="espaço lógico, ex.: 10KiB")


def _mem_create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.memory.paging.create(args.pid, args.tamanho)
    return CommandResult.of(*render_space_created(info))


def _mem_destroy(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.memory.paging.destroy(args.pid)
    swapped = sum(1 for page in info.pages if page.swap_slot is not None)
    return CommandResult.of(
        f"espaço do processo {info.pid} liberado: {info.resident} moldura(s) e "
        f"{swapped} slot(s) de swap devolvidos"
    )


def _configure_access(parser: argparse.ArgumentParser) -> None:
    _pid_argument(parser)
    parser.add_argument("endereco", type=address_argument, help="ex.: 8200, 0x2008")
    parser.add_argument("--write", action="store_true", help="acesso de escrita")


def _mem_access(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    paging = context.simulator.memory.paging
    result = paging.access(args.pid, args.endereco, write=args.write)
    return CommandResult.of(
        f"[t={result.tick}] {describe_access(result)}",
        *render_translation(result.translation, paging.page_size)[1:],
    )


def _configure_refs(parser: argparse.ArgumentParser) -> None:
    _pid_argument(parser)
    parser.add_argument(
        "referencias",
        nargs="+",
        type=reference_argument,
        help="páginas na ordem de acesso; sufixo w para escrita (ex.: 0 1 2w 0)",
    )


def _mem_refs(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    paging = context.simulator.memory.paging
    before = paging.space(args.pid).counters
    lines = []
    for page, write in args.referencias:
        result = paging.access(args.pid, page * paging.page_size, write=write)
        lines.append(f"[t={result.tick}] {describe_access(result)}")
    after = paging.space(args.pid).counters
    faults, total = after.faults - before.faults, after.accesses - before.accesses
    lines.append(
        f"{plural(total, 'referência', 'referências')}: acertos {total - faults}; "
        f"page faults {faults} ({percent(faults, total)})"
    )
    return CommandResult.of(*lines)


def _configure_translate(parser: argparse.ArgumentParser) -> None:
    _pid_argument(parser)
    parser.add_argument("endereco", type=address_argument)


def _mem_translate(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    paging = context.simulator.memory.paging
    translation = paging.translate(args.pid, args.endereco)
    return CommandResult.of(*render_translation(translation, paging.page_size))


def _mem_table(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(
        *render_page_table(context.simulator.memory.paging.space(args.pid))
    )


def _mem_frames(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    paging = context.simulator.memory.paging
    used, total = paging.swap_usage()
    lines = render_frames(paging.frames(), paging.policy)
    lines.append(f"swap: {used} de {total} slots ocupados")
    lines.extend(
        f"  slot {slot}: PID {pid}, página {page} (versão {version})"
        for slot, pid, page, version in paging.swap_slots()
    )
    return CommandResult.of(*lines)


def _configure_policy(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("politica", type=policy_argument, help="lru ou segunda-chance")


def _mem_policy(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    context.simulator.memory.paging.set_policy(args.politica)
    return CommandResult.of(
        f"política de substituição: {args.politica.value} (vale para os próximos "
        "page faults)"
    )


def _mem_stats(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    memory = context.simulator.memory
    paging = memory.paging
    lines = [render_counters("total", paging.totals)]
    lines.extend(
        render_counters(f"  PID {pid}", paging.space(pid).counters)
        for pid in paging.pids()
    )
    lines.extend(render_fragmentation(memory.fragmentation(), paging.page_size))
    return CommandResult.of(*lines)


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.MEMORY
    for command in (
        Command(
            "mem_status", group, "mapa da RAM e estado da região reservada", _mem_status
        ),
        Command(
            "mem_reserve",
            group,
            "reserva um intervalo contíguo na região reservada",
            _mem_reserve,
            _configure_reserve,
        ),
        Command(
            "mem_release",
            group,
            "libera um segmento da região reservada",
            _mem_release,
            _configure_release,
        ),
        Command(
            "mem_compact",
            group,
            "compacta a região reservada (move só os realocáveis)",
            _mem_compact,
        ),
        Command(
            "mem_fit",
            group,
            "escolhe first-fit ou best-fit na região reservada",
            _mem_fit,
            _configure_fit,
        ),
        Command(
            "mem_create",
            group,
            "cria o espaço de endereçamento paginado de um processo",
            _mem_create,
            _configure_create,
        ),
        Command(
            "mem_destroy",
            group,
            "libera as molduras e o swap de um processo",
            _mem_destroy,
            _pid_argument,
        ),
        Command(
            "mem_access",
            group,
            "acessa um endereço lógico (trata page faults)",
            _mem_access,
            _configure_access,
        ),
        Command(
            "mem_refs",
            group,
            "acessa uma sequência de páginas (ex.: 0 1 2w 0)",
            _mem_refs,
            _configure_refs,
        ),
        Command(
            "mem_translate",
            group,
            "traduz um endereço sem acessá-lo (falha se não residente)",
            _mem_translate,
            _configure_translate,
        ),
        Command(
            "mem_table",
            group,
            "mostra a tabela de páginas de um processo",
            _mem_table,
            _pid_argument,
        ),
        Command(
            "mem_seg_create",
            group,
            "cria uma tabela de segmentos (base e limite) na região reservada",
            _mem_seg_create,
            _configure_seg_create,
        ),
        Command(
            "mem_seg_table",
            group,
            "mostra a tabela de segmentos de um dono (ex.: P3)",
            _mem_seg_table,
            _configure_seg_owner,
        ),
        Command(
            "mem_seg_access",
            group,
            "traduz (segmento, deslocamento) com checagem de limite e proteção",
            _mem_seg_access,
            _configure_seg_access,
        ),
        Command(
            "mem_seg_free",
            group,
            "libera todos os segmentos de uma tabela",
            _mem_seg_free,
            _configure_seg_owner,
        ),
        Command("mem_frames", group, "mostra as molduras e o swap", _mem_frames),
        Command(
            "mem_policy",
            group,
            "escolhe a substituição: lru ou segunda-chance",
            _mem_policy,
            _configure_policy,
        ),
        Command(
            "mem_stats",
            group,
            "acertos, page faults, swap e fragmentação",
            _mem_stats,
        ),
    ):
        registry.register(command)
