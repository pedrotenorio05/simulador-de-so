"""Apresentação dos resultados do sistema de arquivos (etapa 1).

Nada aqui calcula regra de negócio: os números vêm dos instantâneos e do
relatório de disco produzidos pelo serviço do FS.
"""

from collections.abc import Callable, Iterable

from simulador_so.domain.units import format_bytes
from simulador_so.filesystem.allocation import ExternalFragmentation
from simulador_so.filesystem.block_device import BlockKind
from simulador_so.filesystem.diagnostics import DiskReport, FileAllocation
from simulador_so.filesystem.service import (
    CompactionResult,
    DirectoryInfo,
    FileInfo,
    FileSystemStatus,
    TreeEntry,
)
from simulador_so.security.permissions import format_mode

MAP_COLUMNS = 32
MAP_GROUP = 8
BLOCK_SYMBOLS = {
    BlockKind.FREE: ".",
    BlockKind.METADATA: "M",
    BlockKind.INDEX: "I",
    BlockKind.DATA: "D",
}


# --- formatação básica --------------------------------------------------------


def plural(count: int, singular: str, plural_form: str) -> str:
    return f"{count} {singular if count == 1 else plural_form}"


def render_size(size: int) -> str:
    """Tamanho na maior unidade e, a partir de 1 KiB, também em bytes."""
    return format_bytes(size, exact=size >= 1024)


def percent(part: int, whole: int) -> str:
    if whole == 0:
        return "0%"
    value = 100 * part / whole
    if part < whole:
        value = min(value, 99.9)  # não arredonda para 100% o que não é inteiro
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{text.replace('.', ',')}%"


def block_ranges(blocks: Iterable[int]) -> str:
    """Lista de blocos com faixas compactadas: ``(2, 3, 4, 7) -> "2-4, 7"``."""
    ordered = list(blocks)
    if not ordered:
        return "nenhum"
    parts: list[str] = []
    start = previous = ordered[0]
    for block in [*ordered[1:], None]:
        if block is not None and block == previous + 1:
            previous = block
            continue
        parts.append(str(start) if start == previous else f"{start}-{previous}")
        if block is not None:
            start = previous = block
    return ", ".join(parts)


# --- árvore -------------------------------------------------------------------


OwnerNames = Callable[[int, int], tuple[str, str]]
"""Traduz (uid, gid) para (nome do dono, nome do grupo)."""


def render_tree(root: TreeEntry, names: OwnerNames | None = None) -> list[str]:
    """Árvore no estilo do utilitário ``tree``, com resumo de contagens.

    Com ``names`` (opção ``-l``), cada linha mostra modo, dono e grupo.
    Diretórios que o usuário não pode listar aparecem sem conteúdo, marcados.
    """
    if not root.is_directory:
        return [_tree_label(root, names, root.path)]
    lines = [root.path]
    directories = files = 0

    def walk(children: tuple[TreeEntry, ...], prefix: str) -> None:
        nonlocal directories, files
        for index, child in enumerate(children):
            last = index == len(children) - 1
            branch = "└── " if last else "├── "
            lines.append(f"{prefix}{branch}{_tree_label(child, names)}")
            if child.is_directory:
                directories += 1
                walk(child.children, prefix + ("    " if last else "│   "))
            else:
                files += 1

    if names is not None:
        lines[0] = f"{_long_prefix(root, names)}{root.path}"
    walk(root.children, "")
    lines.append("")
    lines.append(
        f"{plural(directories, 'diretório', 'diretórios')}, "
        f"{plural(files, 'arquivo', 'arquivos')}"
    )
    return lines


def _tree_label(
    entry: TreeEntry, names: OwnerNames | None, name: str | None = None
) -> str:
    label = name if name is not None else entry.name
    prefix = _long_prefix(entry, names) if names is not None else ""
    if entry.is_directory:
        denied = " [sem permissão para listar]" if entry.denied else ""
        return f"{prefix}{label}/{denied}"
    assert entry.size is not None
    locked = " [cifrado]" if entry.encrypted else ""
    return f"{prefix}{label} ({format_bytes(entry.size)}){locked}"


def _long_prefix(entry: TreeEntry, names: OwnerNames) -> str:
    owner, group = names(entry.owner, entry.group)
    mode = format_mode(entry.mode, directory=entry.is_directory, acl=entry.acl)
    return f"{mode} {owner}:{group} "


def render_ownership(info: FileInfo | DirectoryInfo, names: OwnerNames) -> str:
    owner, group = names(info.owner, info.group)
    directory = isinstance(info, DirectoryInfo)
    return (
        f"permissões: {format_mode(info.mode, directory=directory, acl=info.acl)} "
        f"({info.mode:03o}); dono: {owner}; grupo: {group}"
    )


# --- arquivos -----------------------------------------------------------------


def render_allocation(
    data_blocks: tuple[int, ...],
    overhead_blocks: tuple[int, ...],
    allocated: int,
    last_block_bytes: int,
    internal_fragmentation: int,
    block_size: int,
) -> list[str]:
    """Linhas de alocação de um arquivo, com a fragmentação interna explicada."""
    if not data_blocks:
        return ["blocos: nenhum (arquivo vazio não ocupa blocos)"]
    lines = [
        f"blocos de dados: {block_ranges(data_blocks)} "
        f"({plural(len(data_blocks), 'bloco', 'blocos')})"
    ]
    if overhead_blocks:
        lines.append(
            f"bloco de índice: {block_ranges(overhead_blocks)} "
            "(overhead de metadados, não conta como dado)"
        )
    lines += [
        f"capacidade alocada a dados: {render_size(allocated)}",
        f"bytes válidos no último bloco: {render_size(last_block_bytes)} "
        f"de {format_bytes(block_size)}",
        f"fragmentação interna: {render_size(internal_fragmentation)}"
        + (
            f" — {percent(internal_fragmentation, block_size)} do último bloco, "
            f"{percent(internal_fragmentation, allocated)} do espaço alocado"
            if internal_fragmentation
            else ""
        ),
    ]
    return lines


def _file_allocation_lines(info: FileInfo, block_size: int) -> list[str]:
    return render_allocation(
        info.data_blocks,
        info.overhead_blocks,
        info.allocated_bytes,
        info.last_block_bytes,
        info.internal_fragmentation,
        block_size,
    )


def render_created(info: FileInfo, block_size: int) -> list[str]:
    return [
        f"arquivo criado: {info.path} — {render_size(info.size)}, "
        f"conteúdo {info.content_mode.value}",
        *(f"  {line}" for line in _file_allocation_lines(info, block_size)),
    ]


def render_written(info: FileInfo, previous_size: int, block_size: int) -> list[str]:
    return [
        f"arquivo gravado: {info.path} — {render_size(info.size)} "
        f"(antes: {render_size(previous_size)})",
        *(f"  {line}" for line in _encryption_lines(info)),
        *(f"  {line}" for line in _file_allocation_lines(info, block_size)),
    ]


def render_file_contents(info: FileInfo, block_size: int) -> list[str]:
    lines = [
        f"arquivo: {info.path}",
        f"tamanho lógico: {render_size(info.size)}",
        f"conteúdo: {info.content_mode.value}",
        *_encryption_lines(info),
        *_file_allocation_lines(info, block_size),
    ]
    if info.content is None:
        lines.append(
            "(arquivo sintético: os blocos estão alocados, mas sem bytes reais)"
        )
    elif not info.content:
        lines.append("(arquivo vazio)")
    else:
        lines.append("---")
        lines.extend(info.content.decode("utf-8", errors="replace").splitlines())
    return lines


def _encryption_lines(info: FileInfo) -> list[str]:
    if not info.encrypted:
        return []
    return [
        f"criptografia: AES-256-GCM; {info.stored_size} B gravados nos blocos "
        "(nonce + ciphertext + etiqueta); a chave fica fora do disco"
    ]


def render_stat(
    info: FileInfo | DirectoryInfo, block_size: int, names: OwnerNames | None = None
) -> list[str]:
    ownership = [render_ownership(info, names)] if names is not None else []
    if isinstance(info, DirectoryInfo):
        return [
            f"diretório: {info.path}",
            f"inode: {info.inode}",
            *ownership,
            f"entradas: {info.entries}",
            f"criado em: {info.created_at} ms; modificado em: {info.modified_at} ms",
            "blocos: nenhum (diretórios ficam nos metadados reservados)",
        ]
    return [
        f"arquivo: {info.path}",
        f"inode: {info.inode}",
        *ownership,
        f"tamanho lógico: {render_size(info.size)}",
        f"conteúdo: {info.content_mode.value}",
        *_encryption_lines(info),
        f"criado em: {info.created_at} ms; modificado em: {info.modified_at} ms",
        *_file_allocation_lines(info, block_size),
    ]


# --- estado do disco ----------------------------------------------------------


def render_fs_status(
    report: DiskReport, status: FileSystemStatus, cwd: str, *, details: bool
) -> list[str]:
    lines = [
        f"Sistema de arquivos simulado — alocação {report.strategy}",
        f"disco: {report.total_blocks} blocos de {format_bytes(report.block_size)} "
        f"= {render_size(report.capacity_bytes)}",
        f"blocos: {plural(report.free_blocks, 'livre', 'livres')}, "
        f"{report.data_blocks} de dados, {report.index_blocks} de índice, "
        f"{plural(report.metadata_blocks, 'reservado', 'reservados')} a metadados",
        f"espaço livre: {plural(report.free_blocks, 'bloco', 'blocos')} "
        f"= {render_size(report.free_bytes)}",
        f"árvore: {plural(status.directories, 'diretório', 'diretórios')} "
        f"(incluindo /), {plural(status.files, 'arquivo', 'arquivos')} "
        f"({plural(status.synthetic_files, 'sintético', 'sintéticos')}, "
        f"{status.stored_files} com conteúdo armazenado)",
        f"tamanho lógico dos arquivos: {render_size(report.logical_bytes)}",
        f"capacidade alocada a dados: {render_size(report.allocated_data_bytes)}",
        f"fragmentação interna total: {render_size(report.internal_fragmentation)}",
        f"overhead de metadados: "
        f"{plural(report.metadata_blocks + report.index_blocks, 'bloco', 'blocos')} "
        f"= {render_size(report.overhead_bytes)} "
        f"({plural(report.metadata_blocks, 'reservado', 'reservados')} "
        f"+ {report.index_blocks} de índice)",
        f"fragmentação externa: {report.external_fragmentation.explanation}",
        *_fragmentation_metrics(report.external_fragmentation),
        "compactação: "
        + ("necessária" if report.compaction.needed else "não necessária")
        + f" — {report.compaction.reason}",
        f"maior arquivo novo possível agora: {render_size(report.largest_new_file)} "
        f"(máximo da estratégia: {format_bytes(report.max_file_size)})",
        f"diretório de trabalho: {cwd}",
    ]
    if details:
        lines += ["", *render_block_map(report), "", *render_runs(report)]
        lines += ["", *render_file_table(report)]
    return lines


def _fragmentation_metrics(fragmentation: ExternalFragmentation) -> list[str]:
    if not fragmentation.applicable or fragmentation.free_runs <= 1:
        return []
    share = percent(
        fragmentation.free_blocks - fragmentation.largest_free_run,
        fragmentation.free_blocks,
    )
    return [f"  espaço livre fora do maior trecho contíguo: {share}"]


def _free_space_summary(fragmentation: ExternalFragmentation) -> str:
    return (
        f"{plural(fragmentation.free_blocks, 'bloco livre', 'blocos livres')} em "
        f"{plural(fragmentation.free_runs, 'trecho', 'trechos')} "
        f"(maior: {fragmentation.largest_free_run})"
    )


def render_compaction(result: CompactionResult) -> list[str]:
    if not result.moved:
        lines = ["disco já compactado: nenhum arquivo precisou ser movido"]
    else:
        lines = [
            f"compactação concluída: "
            f"{plural(len(result.moved), 'arquivo movido', 'arquivos movidos')}, "
            f"{plural(result.blocks_moved, 'bloco copiado', 'blocos copiados')}"
        ]
        lines += [
            f"  {m.path}: blocos {block_ranges(m.old_blocks)} → "
            f"{block_ranges(m.new_blocks)}"
            for m in result.moved
        ]
    lines += [
        f"espaço livre antes: {_free_space_summary(result.before)}",
        f"espaço livre depois: {_free_space_summary(result.after)}",
    ]
    return lines


def render_block_map(report: DiskReport) -> list[str]:
    legend = ", ".join(
        f"{symbol} {kind.value}" for kind, symbol in BLOCK_SYMBOLS.items()
    )
    lines = [f"mapa de blocos ({legend}):"]
    width = len(str(report.total_blocks - 1))
    kinds = report.block_kinds
    for row_start in range(0, len(kinds), MAP_COLUMNS):
        row = kinds[row_start : row_start + MAP_COLUMNS]
        groups = [
            "".join(BLOCK_SYMBOLS[kind] for kind in row[i : i + MAP_GROUP])
            for i in range(0, len(row), MAP_GROUP)
        ]
        lines.append(f"  {str(row_start).rjust(width)}  {' '.join(groups)}")
    return lines


def render_runs(report: DiskReport) -> list[str]:
    lines = ["blocos por proprietário:"]
    labels = [
        str(run.start) if run.count == 1 else f"{run.start}-{run.end}"
        for run in report.runs
    ]
    width = max(len(label) for label in labels)
    kind_width = max(len(run.kind.value) for run in report.runs)
    for label, run in zip(labels, report.runs, strict=True):
        row = f"  {label.ljust(width)}  "
        if run.owner_path:
            lines.append(f"{row}{run.kind.value.ljust(kind_width)}  {run.owner_path}")
        else:
            lines.append(f"{row}{run.kind.value}")
    return lines


def render_file_table(report: DiskReport) -> list[str]:
    if not report.files:
        return ["arquivos: nenhum"]
    lines = ["arquivos:"]
    for file in report.files:
        lines.append(_file_heading(file))
        lines += [
            f"    {line}"
            for line in render_allocation(
                file.data_blocks,
                file.overhead_blocks,
                file.allocated_bytes,
                file.last_block_bytes,
                file.internal_fragmentation,
                report.block_size,
            )
        ]
    return lines


def _file_heading(file: FileAllocation) -> str:
    size = render_size(file.size)
    if file.cipher_overhead:
        plain = render_size(file.logical_size)
        size = f"{plain} em claro, {file.size} B gravados (cifrado)"
    return f"  {file.path} — {size}, {file.content_mode.value} (inode {file.inode})"
