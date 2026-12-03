"""Comandos da etapa 5: processos e escalonamento."""

import argparse
import random

from simulador_so.config import MAX_PRIORITY_LEVEL, MIN_PRIORITY_LEVEL
from simulador_so.domain.errors import InvalidArgument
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
    size_argument,
)
from simulador_so.interfaces.cli.memory_commands import (
    reference_argument,
    segments_argument,
)
from simulador_so.interfaces.cli.process_renderer import (
    render_created,
    render_gantt,
    render_metrics,
    render_mutexes,
    render_queues,
    render_table,
    render_thread_created,
    render_trace,
)
from simulador_so.io.models import Operation
from simulador_so.processes.models import PageReference, ProcessKind, SyncOp, Syscall
from simulador_so.processes.sync import validate_mutex_name
from simulador_so.processes.workload import MAX_RANDOM_PROCESSES, random_workload


def kind_argument(text: str) -> ProcessKind:
    try:
        return ProcessKind.parse(text)
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None


OPERATIONS = {
    "read": Operation.READ,
    "r": Operation.READ,
    "leitura": Operation.READ,
    "write": Operation.WRITE,
    "w": Operation.WRITE,
    "gravacao": Operation.WRITE,
    "gravação": Operation.WRITE,
}


def syscall_argument(text: str) -> Syscall:
    """``MS:OPERAÇÃO:ALVO``: depois de MS ms de CPU, lê ou grava a trilha ALVO
    (``120``) ou o bloco do FS (``b40``). Ex.: ``3:read:120``, ``5:write:b40``."""
    parts = text.split(":")
    usage = "use MS:read|write:TRILHA ou MS:read|write:bBLOCO (ex.: 3:read:120)"
    if len(parts) != 3:
        raise argparse.ArgumentTypeError(f"syscall inválida: {text!r}; {usage}")
    at_text, operation_text, target = (part.strip() for part in parts)
    operation = OPERATIONS.get(operation_text.lower())
    block = target[1:] if target[:1].lower() == "b" else None
    number = block if block is not None else target
    if not at_text.isdigit() or operation is None or not number.isdigit():
        raise argparse.ArgumentTypeError(f"syscall inválida: {text!r}; {usage}")
    if block is not None:
        return Syscall(int(at_text), operation, block=int(number))
    return Syscall(int(at_text), operation, track=int(number))


def _sync_argument(text: str, acquire: bool) -> SyncOp:
    at_text, separator, name = text.partition(":")
    if not separator or not at_text.strip().isdigit() or not name.strip():
        raise argparse.ArgumentTypeError(
            f"inválido: {text!r}; use MS:NOME (ex.: 2:conta)"
        )
    try:
        validate_mutex_name(name.strip())
    except InvalidArgument as error:
        raise argparse.ArgumentTypeError(error.message) from None
    return SyncOp(int(at_text), acquire, name.strip())


def lock_argument(text: str) -> SyncOp:
    """``MS:NOME``: depois de MS ms de CPU, tenta adquirir o mutex NOME."""
    return _sync_argument(text, acquire=True)


def unlock_argument(text: str) -> SyncOp:
    """``MS:NOME``: depois de MS ms de CPU, libera o mutex NOME."""
    return _sync_argument(text, acquire=False)


def refs_argument(text: str) -> tuple[PageReference, ...]:
    """Sequência de páginas, ciclada a cada ms de CPU: ``"0 1 2w 0"``."""
    refs = []
    for token in text.replace(",", " ").split():
        page, write = reference_argument(token)
        refs.append(PageReference(page, write))
    if not refs:
        raise argparse.ArgumentTypeError("informe ao menos uma página")
    return tuple(refs)


def switch_argument(text: str) -> bool:
    value = text.strip().lower()
    if value in {"sim", "on", "s", "ligada", "true"}:
        return True
    if value in {"nao", "não", "off", "n", "desligada", "false"}:
        return False
    raise argparse.ArgumentTypeError(f"use sim ou não (recebido: {text!r})")


def _configure_create(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("nome")
    parser.add_argument(
        "--burst", type=positive_int_argument, required=True, help="CPU total, em ms"
    )
    parser.add_argument(
        "--priority",
        type=positive_int_argument,
        default=3,
        help=f"{MIN_PRIORITY_LEVEL} (mais alta) a {MAX_PRIORITY_LEVEL} (padrão: 3)",
    )
    parser.add_argument(
        "--arrival",
        type=non_negative_int_argument,
        default=0,
        help="chegada, em ms a partir de agora (padrão: 0)",
    )
    parser.add_argument(
        "--memory",
        type=size_argument,
        help="memória (normal: espaço paginado; critical: região reservada)",
    )
    parser.add_argument(
        "--segments",
        type=segments_argument,
        default=(),
        help='critical: tabela de segmentos (ex.: "código:1KiB:ro dados:2KiB")',
    )
    parser.add_argument(
        "--refs",
        type=refs_argument,
        default=(),
        help='páginas acessadas a cada ms de CPU, em ciclo (ex.: "0 1 2w 0")',
    )
    parser.add_argument(
        "--syscall",
        type=syscall_argument,
        action="append",
        default=[],
        help="E/S depois de MS ms de CPU: MS:read|write:TRILHA ou :bBLOCO; repetível",
    )
    parser.add_argument(
        "--lock",
        type=lock_argument,
        action="append",
        default=[],
        help="adquire um mutex depois de MS ms de CPU: MS:NOME; repetível",
    )
    parser.add_argument(
        "--unlock",
        type=unlock_argument,
        action="append",
        default=[],
        help="libera um mutex depois de MS ms de CPU: MS:NOME; repetível",
    )
    parser.add_argument(
        "--kind",
        type=kind_argument,
        default=ProcessKind.NORMAL,
        help="normal ou critical",
    )


def _proc_create(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.processes.create(
        args.nome,
        args.burst,
        priority=args.priority,
        kind=args.kind,
        arrival=args.arrival,
        memory=args.memory,
        refs=args.refs,
        syscalls=args.syscall,
        sync=[*args.lock, *args.unlock],
        segments=args.segments,
    )
    return CommandResult.of(*render_created(info))


def _configure_thread(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("pid", type=positive_int_argument, help="PID do processo")
    parser.add_argument("nome")
    parser.add_argument(
        "--burst",
        type=positive_int_argument,
        required=True,
        help="CPU da thread, em ms",
    )
    parser.add_argument(
        "--refs",
        type=refs_argument,
        default=(),
        help='páginas do processo acessadas a cada ms de CPU (ex.: "0 1w")',
    )
    parser.add_argument("--syscall", type=syscall_argument, action="append", default=[])
    parser.add_argument("--lock", type=lock_argument, action="append", default=[])
    parser.add_argument("--unlock", type=unlock_argument, action="append", default=[])


def _proc_thread(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    info = context.simulator.processes.create_thread(
        args.pid,
        args.nome,
        args.burst,
        refs=args.refs,
        syscalls=args.syscall,
        sync=[*args.lock, *args.unlock],
    )
    return CommandResult.of(*render_thread_created(info))


def _proc_mutex(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(*render_mutexes(context.simulator.processes.mutexes.info()))


def _configure_random(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("quantidade", type=positive_int_argument)
    parser.add_argument(
        "--seed",
        type=int,
        help="semente própria (padrão: o gerador do simulador, ajustado por --seed)",
    )


def _proc_random(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    simulator = context.simulator
    if args.quantidade > MAX_RANDOM_PROCESSES:
        raise InvalidArgument(f"no máximo {MAX_RANDOM_PROCESSES} processos por vez")
    rng = simulator.rng if args.seed is None else random.Random(args.seed)
    specs = random_workload(
        rng,
        args.quantidade,
        page_size=simulator.memory.paging.page_size,
        tracks=simulator.io.disk.tracks,
    )
    lines = [
        f"{len(specs)} processos gerados "
        + (
            "com a semente do simulador"
            if args.seed is None
            else f"com a semente {args.seed}"
        )
    ]
    for spec in specs:
        info = simulator.processes.create(
            spec.name,
            spec.burst,
            priority=spec.priority,
            arrival=spec.arrival,
            memory=spec.memory,
            refs=spec.refs,
            syscalls=spec.syscalls,
        )
        syscall = (
            f"; syscall de {info.syscalls[0].operation.value} na trilha "
            f"{info.syscalls[0].track} em {info.syscalls[0].at} ms"
            if info.syscalls
            else ""
        )
        lines.append(
            f"  P{info.pid} ({info.name}): prioridade {info.priority}, chegada "
            f"{info.arrival} ms, burst {info.burst} ms, refs "
            + " ".join(str(ref) for ref in info.refs)
            + syscall
        )
    return CommandResult.of(*lines)


def _proc_list(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    manager = context.simulator.processes
    return CommandResult.of(
        *render_table(manager.processes(), manager.now),
        *render_queues(manager.ready_queues(), manager.running),
    )


def _configure_run(parser: argparse.ArgumentParser) -> None:
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--ticks", type=positive_int_argument, help="avança N ms")
    limit.add_argument(
        "--until", type=non_negative_int_argument, help="avança até o instante T"
    )


def _proc_run(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    manager = context.simulator.processes
    start = manager.now
    events = manager.run(ticks=args.ticks, until=args.until)
    lines = render_trace(events)
    lines.append(
        f"simulação de {start} a {manager.now} ms"
        + ("" if manager.active() else "; todos os processos concluídos")
    )
    return CommandResult.of(*lines)


def _proc_step(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    manager = context.simulator.processes
    start = manager.now
    events = manager.step()
    return CommandResult.of(
        *render_trace(events),
        f"tick {start}→{manager.now} ms",
        *render_queues(manager.ready_queues(), manager.running),
    )


def _proc_timeline(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    manager = context.simulator.processes
    return CommandResult.of(
        *render_gantt(manager.processes(), manager.cpu_timeline, manager.now)
    )


def _proc_trace(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    events = context.simulator.processes.trace
    return CommandResult.of(*(render_trace(events) or ["nenhum evento ainda"]))


def _proc_metrics(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    return CommandResult.of(*render_metrics(context.simulator.processes.metrics()))


def _configure_sched(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--quantum", type=positive_int_argument, help="em ms")
    parser.add_argument(
        "--preemption",
        type=switch_argument,
        help="preempção por prioridade: sim ou não",
    )


def _proc_sched(context: CommandContext, args: argparse.Namespace) -> CommandResult:
    manager = context.simulator.processes
    manager.configure(quantum=args.quantum, preemption=args.preemption)
    return CommandResult.of(
        f"escalonador: prioridade ({MIN_PRIORITY_LEVEL} = mais alta) + Round-Robin "
        f"com quantum de {manager.quantum} ms; preempção por prioridade "
        f"{'ligada' if manager.preemption else 'desligada'}"
    )


def register(registry: CommandRegistry) -> None:
    group = CommandGroup.PROCESSES
    for command in (
        Command(
            "proc_create", group, "cria um processo", _proc_create, _configure_create
        ),
        Command("proc_list", group, "processos, estados e filas de pronto", _proc_list),
        Command(
            "proc_run",
            group,
            "avança a simulação (até concluir, --ticks N ou --until T)",
            _proc_run,
            _configure_run,
        ),
        Command("proc_step", group, "avança um tick (1 ms)", _proc_step),
        Command(
            "proc_timeline",
            group,
            "linha do tempo (Gantt) por processo",
            _proc_timeline,
        ),
        Command("proc_trace", group, "todos os eventos da simulação", _proc_trace),
        Command(
            "proc_metrics",
            group,
            "TAT, espera, resposta, CPU, utilização e trocas de contexto",
            _proc_metrics,
        ),
        Command(
            "proc_thread",
            group,
            "cria uma thread num processo (divide a memória dele)",
            _proc_thread,
            _configure_thread,
        ),
        Command(
            "proc_mutex",
            group,
            "mutexes: dono, fila de espera e disputas",
            _proc_mutex,
        ),
        Command(
            "proc_random",
            group,
            "cria N processos aleatórios, reproduzíveis pela semente",
            _proc_random,
            _configure_random,
        ),
        Command(
            "proc_sched",
            group,
            "mostra ou ajusta quantum e preempção",
            _proc_sched,
            _configure_sched,
        ),
    ):
        registry.register(command)
