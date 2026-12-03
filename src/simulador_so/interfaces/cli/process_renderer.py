"""Apresentação dos processos (etapa 5)."""

from simulador_so.interfaces.cli.fs_renderer import percent, render_size
from simulador_so.processes.models import ProcessState
from simulador_so.processes.service import (
    ProcessInfo,
    SystemMetrics,
    TraceEvent,
)
from simulador_so.processes.sync import MutexInfo

GANTT_SYMBOL = {
    ProcessState.NEW: " ",
    ProcessState.READY: ".",
    ProcessState.RUNNING: "#",
    ProcessState.BLOCKED: "b",
    ProcessState.DONE: " ",
}
MAX_GANTT_WIDTH = 120


def render_process(info: ProcessInfo) -> str:
    return (
        f"P{info.pid} ({info.name}): {info.kind.value}, prioridade {info.priority}, "
        f"chegada em {info.arrival} ms, burst {info.burst} ms"
    )


def render_created(info: ProcessInfo) -> list[str]:
    lines = [f"processo criado: {render_process(info)}"]
    if info.segment is not None:
        lines.append(
            f"  memória: segmentação, {render_size(info.memory or 0)} na região "
            f"reservada (sem paginação; tabela em mem_seg_table {info.segment})"
        )
    elif info.memory is not None:
        lines.append(
            f"  memória: espaço paginado de {render_size(info.memory)} (PID {info.pid})"
        )
    if info.refs:
        lines.append(
            "  referências por ms de CPU, em ciclo: "
            + " ".join(str(ref) for ref in info.refs)
        )
    for syscall in info.syscalls:
        lines.append(
            f"  syscall depois de {syscall.at} ms de CPU: {syscall.operation.value} "
            f"({syscall.target()})"
        )
    for op in info.sync:
        action = "lock" if op.acquire else "unlock"
        lines.append(f"  {op.mutex}: {action} depois de {op.at} ms de CPU")
    return lines


def render_mutexes(mutexes: tuple[MutexInfo, ...]) -> list[str]:
    if not mutexes:
        return ["nenhum mutex usado ainda"]
    lines = []
    for m in mutexes:
        owner = "livre" if m.owner is None else f"dono P{m.owner}"
        queue = " ".join(f"P{pid}" for pid in m.waiters) or "vazia"
        lines.append(
            f"{m.name}: {owner}; fila: {queue}; aquisições: {m.acquisitions}; "
            f"disputas: {m.contentions}"
        )
    return lines


def render_table(processes: tuple[ProcessInfo, ...], now: int) -> list[str]:
    if not processes:
        return ["nenhum processo"]
    lines = [
        f"instante atual: {now} ms",
        "  PID  nome          tipo      pri  estado      chegada  CPU/burst",
    ]
    for p in processes:
        state = p.state.value
        if p.block_reason:
            state += f" ({p.block_reason})"
        owner = "" if p.is_main_thread else f"  (thread T{p.pid} de P{p.tgid})"
        lines.append(
            f"  {p.pid:>3}  {p.name[:12]:<12}  {p.kind.value:<8}  {p.priority:>3}  "
            f"{state:<10}  {p.arrival:>7}  {p.cpu_used}/{p.burst}{owner}"
        )
    return lines


def render_thread_created(info: ProcessInfo) -> list[str]:
    lines = [
        f"thread criada: T{info.pid} ({info.name}) no processo P{info.tgid}, "
        f"burst {info.burst} ms, prioridade {info.priority} (herdada)",
        "  divide a memória do processo; o TID vem da mesma numeração dos PIDs",
    ]
    if info.refs:
        lines.append(
            "  referências por ms de CPU, em ciclo: "
            + " ".join(str(ref) for ref in info.refs)
        )
    for syscall in info.syscalls:
        lines.append(
            f"  syscall depois de {syscall.at} ms de CPU: {syscall.operation.value} "
            f"({syscall.target()})"
        )
    for op in info.sync:
        action = "lock" if op.acquire else "unlock"
        lines.append(f"  {op.mutex}: {action} depois de {op.at} ms de CPU")
    return lines


def render_trace(events: tuple[TraceEvent, ...]) -> list[str]:
    return [f"t={event.time}: {event.text}" for event in events]


def render_queues(queues: dict[int, tuple[int, ...]], running: int | None) -> list[str]:
    lines = [f"executando: {'—' if running is None else f'P{running}'}"]
    for level, pids in sorted(queues.items()):
        content = " ".join(f"P{pid}" for pid in pids) or "—"
        lines.append(f"  fila {level}: {content}")
    return lines


def render_gantt(
    processes: tuple[ProcessInfo, ...],
    cpu: tuple[tuple[int, int | None], ...],
    now: int,
) -> list[str]:
    if not cpu:
        return ["linha do tempo vazia: a simulação ainda não rodou"]
    start = max(cpu[0][0], now - MAX_GANTT_WIDTH)
    span = range(start, now)
    lines = []
    if start > cpu[0][0]:
        lines.append(f"(mostrando só os últimos {MAX_GANTT_WIDTH} ms)")
    tens = "".join(str(t // 10 % 10) if t % 10 == 0 else " " for t in span)
    units = "".join(str(t % 10) for t in span)
    lines.append(f"{'':>6} {tens}")
    lines.append(f"{'ms':>6} {units}")
    for p in processes:
        row = []
        for t in span:
            row.append(_symbol_at(p, t))
        label = f"P{p.pid}" if p.is_main_thread else f"T{p.pid}"
        lines.append(f"{label:>6} {''.join(row)}")
    executing = dict(cpu)
    lines.append(
        f"{'CPU':>6} "
        + "".join(
            "-" if executing.get(t) is None else _pid_char(executing[t]) for t in span
        )
    )
    lines.append("legenda: # executando, . pronto, b bloqueado; CPU: PID ou - ociosa")
    threads = [p for p in processes if not p.is_main_thread]
    if threads:
        lines.append(
            "threads: " + ", ".join(f"T{p.pid} é de P{p.tgid}" for p in threads)
        )
    return lines


def _symbol_at(p: ProcessInfo, t: int) -> str:
    for interval in p.intervals:
        if interval.start <= t < interval.end:
            return GANTT_SYMBOL[interval.state]
    return " "


def _pid_char(pid: int | None) -> str:
    assert pid is not None
    return str(pid) if pid < 10 else chr(ord("a") + (pid - 10) % 26)


def render_metrics(metrics: SystemMetrics) -> list[str]:
    if not metrics.processes:
        return ["nenhum processo"]
    memory = any(m.accesses for m in metrics.processes)
    header = (
        "  PID  nome          chegada  conclusão  TAT  espera  resposta  CPU  bloqueado"
    )
    lines = [header + ("  acessos  faults" if memory else "")]
    for m in metrics.processes:
        row = (
            f"  {m.pid:>3}  {m.name[:12]:<12}  {m.arrival:>7}  "
            f"{_opt(m.finished_at):>9}  {_opt(m.turnaround):>3}  {m.waiting:>6}  "
            f"{_opt(m.response):>8}  {m.cpu_time:>3}  {m.blocked:>9}"
        )
        if memory:
            row += f"  {m.accesses:>7}  {m.faults:>6}"
        lines.append(row)
    averages = [
        (label, metrics.average(attribute))
        for label, attribute in (
            ("TAT", "turnaround"),
            ("espera", "waiting"),
            ("resposta", "response"),
        )
    ]
    shown = "; ".join(
        f"{label} {_decimal(value)} ms"
        for label, value in averages
        if value is not None
    )
    if shown:
        lines.append(f"médias (processos concluídos): {shown}")
    if metrics.window:
        lines.append(
            f"CPU: ocupada {metrics.busy} de {metrics.window} ms observados "
            f"({metrics.window_start} a {metrics.window_end} ms) → utilização "
            f"{percent(metrics.busy, metrics.window)}"
        )
    among_threads = (
        f" ({metrics.thread_switches} entre threads do mesmo processo)"
        if metrics.thread_switches
        else ""
    )
    lines.append(
        f"despachos: {metrics.dispatches}; trocas de contexto: "
        f"{metrics.context_switches}{among_threads}; preempções: "
        f"{metrics.preemptions}; quantum esgotado: {metrics.quantum_expirations}"
    )
    multi = [g for g in metrics.groups if g.threads > 1]
    if multi:
        lines.append("por processo (somando as threads):")
        lines.append(
            "  PID  nome          threads  chegada  conclusão  TAT  espera  CPU"
        )
        for g in multi:
            lines.append(
                f"  {g.pid:>3}  {g.name[:12]:<12}  {g.threads:>7}  {g.arrival:>7}  "
                f"{_opt(g.finished_at):>9}  {_opt(g.turnaround):>3}  {g.waiting:>6}  "
                f"{g.cpu_time:>3}"
            )
    lines.append(
        "TAT = conclusão − chegada; espera = tempo em PRONTO; resposta = primeiro "
        "despacho − chegada"
    )
    return lines


def _opt(value: int | None) -> str:
    return "—" if value is None else str(value)


def _decimal(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")
