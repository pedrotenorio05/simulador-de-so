"""Diagnóstico do sistema de arquivos: invariantes e relatório de ocupação.

Nada aqui altera o estado. As verificações de invariante são usadas pelos
testes depois de cada operação, bem-sucedida ou não. O relatório de disco
alimenta ``fs_status``.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from simulador_so.filesystem.allocation import (
    AllocationStrategy,
    CompactionAdvice,
    ExternalFragmentation,
    block_layout,
)
from simulador_so.filesystem.block_device import BlockKind
from simulador_so.filesystem.models import ContentMode, Directory, File, FileSystemNode

# --- invariantes da árvore ---------------------------------------------------


def find_tree_inconsistencies(root: Directory) -> list[str]:
    """Lista as violações de invariante da árvore; vazia se ela é íntegra.

    - a raiz não tem pai;
    - cada entrada está indexada pelo próprio nome e aponta para o diretório
      que a contém;
    - cada nó aparece uma única vez (sem ciclos nem compartilhamento) e tem
      inode único;
    - arquivos têm tamanho não negativo.
    """
    problems: list[str] = []
    if root.parent is not None:
        problems.append("a raiz tem pai")
    seen_nodes: set[int] = set()
    seen_inodes: dict[int, str] = {}

    def visit(node: FileSystemNode, location: str) -> None:
        if id(node) in seen_nodes:
            problems.append(f"nó alcançado mais de uma vez: {location}")
            return
        seen_nodes.add(id(node))
        if node.inode in seen_inodes:
            problems.append(
                f"inode {node.inode} repetido: {seen_inodes[node.inode]} e {location}"
            )
        seen_inodes[node.inode] = location
        if isinstance(node, File):
            if node.size < 0:
                problems.append(f"tamanho negativo: {location}")
            return
        assert isinstance(node, Directory)
        for name, child in node.children.items():
            child_location = f"{location.rstrip('/')}/{name}"
            if child.name != name:
                problems.append(
                    f"entrada {child_location} indexada com nome diferente "
                    f"do nó ({child.name!r})"
                )
            if child.parent is not node:
                problems.append(f"pai incorreto: {child_location}")
            visit(child, child_location)

    visit(root, "/")
    return problems


def iter_files(root: Directory) -> Iterator[File]:
    """Arquivos da árvore, em ordem de inode."""
    files: list[File] = []
    stack: list[FileSystemNode] = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, Directory):
            stack.extend(node.children.values())
        elif isinstance(node, File):
            files.append(node)
    yield from sorted(files, key=lambda f: f.inode)


# --- invariantes de alocação -------------------------------------------------


def find_allocation_inconsistencies(
    root: Directory, strategy: AllocationStrategy
) -> list[str]:
    """Confere o disco contra os arquivos da árvore.

    - os blocos reservados continuam marcados como metadado;
    - cada bloco pertence a no máximo um arquivo (sem dupla alocação);
    - todo bloco referenciado por um arquivo está alocado, tem o tipo certo e
      aponta para o proprietário correto;
    - nenhum bloco ocupado fica sem arquivo dono (sem vazamento) e nenhum
      bloco livre guarda dono, bytes ou conteúdo;
    - a quantidade de blocos de dados e os bytes válidos de cada um
      correspondem ao tamanho lógico; arquivos armazenados têm exatamente
      ``size`` bytes nos blocos e sintéticos não têm bytes.
    """
    device = strategy.device
    problems: list[str] = []
    claimed: dict[int, tuple[str, BlockKind]] = {}

    for block in device.blocks():
        if (
            block.index < device.reserved_blocks
            and block.kind is not BlockKind.METADATA
        ):
            problems.append(f"bloco reservado {block.index} não está como metadado")

    for file in iter_files(root):
        path = file.path
        try:
            data = strategy.data_blocks(file.extent, file.size)
            overhead = strategy.overhead_blocks(file.extent, file.size)
        except Exception as error:  # índice corrompido não deve derrubar o diagnóstico
            problems.append(f"{path}: alocação ilegível ({error})")
            continue
        expected = strategy.requirement(file.size)
        if file.size == 0 and file.extent.anchor is not None:
            problems.append(
                f"{path}: arquivo vazio com bloco âncora {file.extent.anchor}"
            )
        if len(data) != expected.data_blocks:
            problems.append(
                f"{path}: {len(data)} blocos de dados, esperados {expected.data_blocks}"
            )
        if len(overhead) != expected.overhead_blocks:
            problems.append(
                f"{path}: {len(overhead)} blocos de controle, "
                f"esperados {expected.overhead_blocks}"
            )
        roles = [(i, BlockKind.DATA) for i in data] + [
            (i, BlockKind.INDEX) for i in overhead
        ]
        for index, kind in roles:
            if not 0 <= index < device.total_blocks:
                problems.append(f"{path}: referencia bloco inexistente {index}")
                continue
            if index in claimed:
                problems.append(
                    f"bloco {index} usado por {claimed[index][0]} e por {path}"
                )
            claimed[index] = (path, kind)
            info = device.info(index)
            if info.kind is not kind or info.owner != file.inode:
                problems.append(
                    f"{path}: bloco {index} deveria ser {kind.value} do inode "
                    f"{file.inode}, mas é {info.kind.value} do inode {info.owner}"
                )
        layout = block_layout(file.size, device.block_size)
        stored = bytearray()
        for index, used in zip(data, layout, strict=False):
            if not 0 <= index < device.total_blocks:
                continue
            info = device.info(index)
            if info.used_bytes != used:
                problems.append(
                    f"{path}: bloco {index} com {info.used_bytes} B válidos, "
                    f"esperados {used}"
                )
            if file.content_mode is ContentMode.SYNTHETIC and info.data is not None:
                problems.append(f"{path}: arquivo sintético com bytes no bloco {index}")
            if file.content_mode is ContentMode.STORED:
                if info.data is None:
                    problems.append(f"{path}: bloco {index} sem os bytes do conteúdo")
                else:
                    stored.extend(info.data)
        if file.content_mode is ContentMode.STORED and len(stored) != file.size:
            problems.append(
                f"{path}: {len(stored)} B armazenados para tamanho lógico {file.size}"
            )

    for block in device.blocks():
        if (
            block.kind in (BlockKind.INDEX, BlockKind.DATA)
            and block.index not in claimed
        ):
            problems.append(
                f"bloco {block.index} ({block.kind.value}) ocupado sem arquivo dono"
            )
        if block.kind is BlockKind.FREE and (
            block.owner is not None or block.used_bytes or block.data is not None
        ):
            problems.append(f"bloco livre {block.index} ainda guarda dono ou dados")
    return problems


# --- relatório de ocupação ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class FileAllocation:
    path: str
    inode: int
    size: int
    content_mode: ContentMode
    data_blocks: tuple[int, ...]
    overhead_blocks: tuple[int, ...]
    allocated_bytes: int
    last_block_bytes: int
    internal_fragmentation: int
    cipher_overhead: int = 0
    """Num arquivo cifrado, bytes de nonce e etiqueta incluídos em ``size``."""

    @property
    def logical_size(self) -> int:
        return self.size - self.cipher_overhead


@dataclass(frozen=True, slots=True)
class BlockRun:
    """Sequência de blocos consecutivos com o mesmo tipo e proprietário."""

    start: int
    end: int
    kind: BlockKind
    owner_path: str | None

    @property
    def count(self) -> int:
        return self.end - self.start + 1


@dataclass(frozen=True, slots=True)
class DiskReport:
    strategy: str
    block_size: int
    total_blocks: int
    capacity_bytes: int
    metadata_blocks: int
    index_blocks: int
    data_blocks: int
    free_blocks: int
    files: tuple[FileAllocation, ...]
    internal_fragmentation: int
    external_fragmentation: ExternalFragmentation
    compaction: CompactionAdvice
    largest_new_file: int
    max_file_size: int
    block_kinds: tuple[BlockKind, ...]
    runs: tuple[BlockRun, ...]

    @property
    def free_bytes(self) -> int:
        return self.free_blocks * self.block_size

    @property
    def overhead_bytes(self) -> int:
        """Bytes de disco gastos com metadados (reservados e blocos de índice)."""
        return (self.metadata_blocks + self.index_blocks) * self.block_size

    @property
    def logical_bytes(self) -> int:
        return sum(file.logical_size for file in self.files)

    @property
    def allocated_data_bytes(self) -> int:
        return sum(file.allocated_bytes for file in self.files)


def file_allocation(file: File, strategy: AllocationStrategy) -> FileAllocation:
    block_size = strategy.device.block_size
    data = strategy.data_blocks(file.extent, file.size)
    layout = block_layout(file.size, block_size)
    allocated = len(data) * block_size
    return FileAllocation(
        path=file.path,
        inode=file.inode,
        size=file.size,
        content_mode=file.content_mode,
        data_blocks=data,
        overhead_blocks=strategy.overhead_blocks(file.extent, file.size),
        allocated_bytes=allocated,
        last_block_bytes=layout[-1] if layout else 0,
        internal_fragmentation=allocated - file.size,
        cipher_overhead=file.cipher_overhead,
    )


def build_disk_report(root: Directory, strategy: AllocationStrategy) -> DiskReport:
    device = strategy.device
    files = tuple(file_allocation(file, strategy) for file in iter_files(root))
    paths = {file.inode: file.path for file in files}
    blocks = list(device.blocks())
    counts = {kind: 0 for kind in BlockKind}
    for block in blocks:
        counts[block.kind] += 1

    runs: list[BlockRun] = []
    for block in blocks:
        owner = paths.get(block.owner) if block.owner is not None else None
        previous = runs[-1] if runs else None
        if (
            previous is not None
            and previous.kind is block.kind
            and previous.owner_path == owner
            and previous.end == block.index - 1
        ):
            runs[-1] = BlockRun(previous.start, block.index, block.kind, owner)
        else:
            runs.append(BlockRun(block.index, block.index, block.kind, owner))

    return DiskReport(
        strategy=strategy.name,
        block_size=device.block_size,
        total_blocks=device.total_blocks,
        capacity_bytes=device.capacity_bytes,
        metadata_blocks=counts[BlockKind.METADATA],
        index_blocks=counts[BlockKind.INDEX],
        data_blocks=counts[BlockKind.DATA],
        free_blocks=counts[BlockKind.FREE],
        files=files,
        internal_fragmentation=sum(file.internal_fragmentation for file in files),
        external_fragmentation=strategy.external_fragmentation(),
        compaction=strategy.compaction_advice(),
        largest_new_file=strategy.largest_new_file(),
        max_file_size=strategy.max_file_size,
        block_kinds=tuple(block.kind for block in blocks),
        runs=tuple(runs),
    )
