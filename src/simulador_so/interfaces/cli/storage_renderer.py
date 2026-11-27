"""Apresentação do RAID e do SSD (etapa 2)."""

from simulador_so.domain.units import format_bytes
from simulador_so.io.raid import (
    ArrayState,
    DiskState,
    PhysicalOp,
    RaidArray,
    RaidLevel,
    RaidResult,
    UnitRole,
)
from simulador_so.io.ssd import SsdStatus, SsdWrite

# --- RAID ------------------------------------------------------------------------


def show_unit(data: bytes) -> str:
    """Conteúdo de uma unidade: texto, se for legível; senão, hexadecimal."""
    stripped = data.rstrip(b"\0")
    if not stripped:
        return "(vazio)"
    try:
        text = stripped.decode("utf-8")
    except UnicodeDecodeError:
        text = ""
    if text and text.isprintable():
        return repr(text)
    return "0x" + data.hex()


def render_physical(ops: tuple[PhysicalOp, ...]) -> list[str]:
    lines = [f"operações físicas ({len(ops)}):"]
    lines += [
        f"  {op.operation.value:<9} disco {op.disk}, faixa {op.row} ({op.role.value})"
        for op in ops
    ]
    return lines


def render_raid_write(array: RaidArray, result: RaidResult) -> list[str]:
    disk, row = array.locate(result.block)
    where = (
        f"faixa {row}"
        if array.level is RaidLevel.RAID1
        else f"faixa {row}, disco {disk}"
    )
    lines = [f"bloco {result.block} gravado no {array.level.value} ({where})"]
    if array.level is RaidLevel.RAID5 and len(result.physical) == 4:
        lines.append(
            "read-modify-write: paridade nova = "
            "paridade antiga ⊕ dado antigo ⊕ dado novo"
        )
    return lines + render_physical(result.physical)


def render_raid_read(array: RaidArray, result: RaidResult) -> list[str]:
    assert result.data is not None
    lines = [f"bloco {result.block}: {show_unit(result.data)}"]
    if result.reconstructed:
        sources = ", ".join(str(op.disk) for op in result.physical)
        lines.append(
            "reconstruído: o disco do dado falhou; "
            f"XOR das unidades dos discos {sources}"
        )
    return lines + render_physical(result.physical)


_STATE_NOTES = {
    ArrayState.OPTIMAL: "todos os membros ativos",
    ArrayState.DEGRADED: "um membro a menos, dados ainda acessíveis pela redundância",
    ArrayState.REBUILDING: "um membro sendo reconstruído",
    ArrayState.FAILED: "membros demais perdidos: dados indisponíveis",
}


def render_array_state(array: RaidArray) -> str:
    state = array.state
    return f"arranjo {array.level.value} {state.value} ({_STATE_NOTES[state]})"


def render_raid_status(array: RaidArray, *, details: bool) -> list[str]:
    capacity = array.capacity_blocks
    lines = [
        f"{array.level.value} — {array.disks} discos × {array.rows} blocos de "
        f"{format_bytes(array.unit_size)}; capacidade: {capacity} blocos lógicos "
        f"({format_bytes(capacity * array.unit_size, exact=True)})",
        f"estado: {array.state.value} ({_STATE_NOTES[array.state]})",
    ]
    if array.level is RaidLevel.RAID5:
        lines.append(
            f"paridade: a da faixa s fica no disco {array.disks - 1} − "
            f"(s mod {array.disks})"
        )
    progress = array.rebuild_progress
    if progress is not None:
        lines.append(f"reconstrução: {progress[0]} de {progress[1]} faixas")
    lines.append("discos:")
    for disk in range(array.disks):
        reads, writes = array.disk_counters(disk)
        lines.append(
            f"  disco {disk}: {array.disk_state(disk).value:<15} "
            f"leituras {reads}, gravações {writes}"
        )
    lines += ["", "mapa (faixa × disco; Dn = bloco lógico n, P = paridade):"]
    header = "  faixa  " + "".join(f"disco {d:<4}" for d in range(array.disks))
    lines.append(header.rstrip())
    for row, cells in enumerate(array.layout()):
        labels = []
        for disk, cell in enumerate(cells):
            label = "P" if cell.role is UnitRole.PARITY else f"D{cell.logical}"
            if array.disk_state(disk) is not DiskState.ACTIVE:
                label += "×"
            labels.append(f"{label:<10}")
        lines.append(f"  {row:<5}  {''.join(labels)}".rstrip())
    if any(array.disk_state(d) is not DiskState.ACTIVE for d in range(array.disks)):
        lines.append("  (× = unidade num disco falho ou em reconstrução)")
    if details:
        lines += ["", "conteúdo das unidades:"]
        for disk in range(array.disks):
            lines.append(f"  disco {disk}:")
            for row in range(array.rows):
                lines.append(f"    faixa {row}: {show_unit(array.unit(disk, row))}")
    return lines


# --- SSD --------------------------------------------------------------------------


def _decimal(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def render_ssd_writes(results: list[SsdWrite], status: SsdStatus) -> list[str]:
    collections = [r.collection for r in results if r.collection is not None]
    pages = "página gravada" if len(results) == 1 else "páginas gravadas"
    lines = [
        f"{len(results)} {pages}, {len(collections)} "
        f"{'coleta de lixo' if len(collections) == 1 else 'coletas de lixo'}"
    ]
    if len(results) <= 10:
        for result in results:
            before = (
                f" (versão anterior em bloco {result.previous[0]}, página "
                f"{result.previous[1]}, agora inválida)"
                if result.previous
                else ""
            )
            lines.append(
                f"  página lógica {result.lpn} → bloco {result.block}, página "
                f"{result.page}{before}"
            )
            gc = result.collection
            if gc is not None:
                swap = (
                    f"; nivelamento: trocou o conteúdo com o bloco {gc.swapped_with}"
                    if gc.swapped_with is not None
                    else ""
                )
                lines.append(
                    f"    coleta de lixo: bloco {gc.victim} apagado, {gc.relocated} "
                    f"páginas válidas realocadas{swap}"
                )
    lines.append(
        f"desgaste: máximo {status.max_erase}, mínimo {status.min_erase} apagamentos; "
        f"amplificação de escrita {_decimal(status.write_amplification)}"
    )
    return lines


def render_ssd_status(status: SsdStatus) -> list[str]:
    blocks = len(status.blocks)
    lines = [
        f"SSD — {blocks} blocos × {status.pages_per_block} páginas de "
        f"{format_bytes(status.page_size)}; {status.logical_pages} páginas lógicas "
        f"(1 bloco de folga); política: {status.policy.value}",
        f"gravações: {status.host_writes} pedidas, {status.flash_writes} na flash "
        f"(amplificação de escrita {_decimal(status.write_amplification)})",
        f"apagamentos: {status.erases} em {status.collections} coletas de lixo"
        f"; {status.leveling_swaps} trocas de nivelamento",
        f"desgaste: máximo {status.max_erase}, mínimo {status.min_erase}, diferença "
        f"{status.wear_spread} (limiar do nivelamento: {status.threshold}); vida útil "
        f"consumida: {_decimal(100 * status.life_used, 1)}% "
        f"(limite de {status.endurance} ciclos por bloco)",
        "",
        "  bloco  apagamentos  válidas  inválidas  livres",
    ]
    lines += [
        f"  {b.index:<5}  {b.erase_count:<11}  {b.valid:<7}  {b.invalid:<9}  {b.free}"
        for b in status.blocks
    ]
    return lines
