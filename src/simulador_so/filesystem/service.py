"""Operações do sistema de arquivos.

:class:`FileSystemService` é o único ponto que altera a árvore. Cada operação
segue a mesma disciplina: **resolver e validar tudo primeiro, alterar depois**.
Por isso uma operação que falha nunca deixa a árvore parcialmente modificada.

Os resultados são devolvidos como instantâneos imutáveis (``FileInfo``,
``DirectoryInfo``, ``TreeEntry``), para que a interface não tenha acesso aos
nós internos. Cada alteração e cada leitura publicam um evento ``fs/...`` —
é por esses eventos que a etapa de E/S vai observar o sistema de arquivos.

Nesta versão o FS é apenas a árvore lógica: arquivos têm tamanho lógico, mas
ainda não ocupam blocos de disco simulado.
"""

from dataclasses import dataclass

from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    AlreadyExists,
    DirectoryBusy,
    DirectoryNotEmpty,
    InvalidPath,
    IsDirectory,
    NotDirectory,
)
from simulador_so.domain.events import EventBus
from simulador_so.domain.validation import require_non_negative_int
from simulador_so.filesystem.diagnostics import find_tree_inconsistencies
from simulador_so.filesystem.models import (
    ContentMode,
    Directory,
    File,
    FileSystemNode,
    NodeMetadata,
)
from simulador_so.filesystem.path_resolver import (
    CURRENT,
    PARENT,
    ParentLookup,
    PathResolver,
    parse_path,
)

EVENT_SOURCE = "fs"


@dataclass(frozen=True, slots=True)
class FileInfo:
    path: str
    inode: int
    size: int
    content: bytes | None
    content_mode: ContentMode
    created_at: int
    modified_at: int


@dataclass(frozen=True, slots=True)
class DirectoryInfo:
    path: str
    inode: int
    entries: int
    created_at: int
    modified_at: int


@dataclass(frozen=True, slots=True)
class MkdirResult:
    """Diretório-alvo e os diretórios efetivamente criados (vazio com ``-p``
    quando tudo já existia)."""

    target: DirectoryInfo
    created: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """Nó de uma listagem em árvore; ``size`` é ``None`` para diretórios."""

    name: str
    path: str
    is_directory: bool
    size: int | None
    children: tuple["TreeEntry", ...]


@dataclass(frozen=True, slots=True)
class FileSystemStatus:
    directories: int
    files: int
    synthetic_files: int
    stored_files: int
    logical_bytes: int
    stored_bytes: int


class FileSystemService:
    """Árvore de diretórios e arquivos do simulador."""

    def __init__(self, clock: SimulationClock, events: EventBus) -> None:
        self._clock = clock
        self._events = events
        self._next_inode = 1
        self._root = Directory(self._allocate_inode(), "", None, self._new_metadata())
        self._resolver = PathResolver(self._root)

    # --- consultas ---------------------------------------------------------

    @property
    def root(self) -> Directory:
        return self._root

    def resolve(self, path: str, cwd: Directory | None = None) -> FileSystemNode:
        """Nó apontado por ``path``. Para uso de outros serviços, só leitura."""
        return self._resolver.resolve(path, cwd)

    def resolve_directory(self, path: str, cwd: Directory | None = None) -> Directory:
        return self._resolver.resolve_directory(path, cwd)

    def stat(
        self, path: str, *, cwd: Directory | None = None
    ) -> FileInfo | DirectoryInfo:
        return _info(self._resolver.resolve(path, cwd))

    def tree(self, path: str = CURRENT, *, cwd: Directory | None = None) -> TreeEntry:
        """Subárvore a partir de ``path``, com entradas em ordem alfabética."""
        return _tree_entry(self._resolver.resolve(path, cwd))

    def status(self) -> FileSystemStatus:
        directories = files = synthetic = logical = stored = 0
        for node in _walk(self._root):
            if isinstance(node, Directory):
                directories += 1
                continue
            assert isinstance(node, File)
            files += 1
            logical += node.size
            if node.content is None:
                synthetic += 1
            else:
                stored += len(node.content)
        return FileSystemStatus(
            directories=directories,
            files=files,
            synthetic_files=synthetic,
            stored_files=files - synthetic,
            logical_bytes=logical,
            stored_bytes=stored,
        )

    def verify_integrity(self) -> list[str]:
        """Inconsistências estruturais da árvore; lista vazia se íntegra."""
        return find_tree_inconsistencies(self._root)

    # --- diretórios --------------------------------------------------------

    def mkdir(
        self, path: str, *, cwd: Directory | None = None, parents: bool = False
    ) -> MkdirResult:
        """Cria um diretório; com ``parents=True``, cria também os ancestrais
        ausentes e não falha se o diretório já existir (``mkdir -p``)."""
        if parents:
            return self._mkdir_parents(path, cwd)
        lookup = self._resolver.resolve_parent(path, cwd)
        self._ensure_absent(lookup)
        directory = self._add_directory(lookup.directory, lookup.name)
        return MkdirResult(_directory_info(directory), (directory.path,))

    def rmdir(self, path: str, *, cwd: Directory | None = None) -> DirectoryInfo:
        """Remove um diretório vazio.

        A raiz não pode ser removida, nem o diretório de trabalho ``cwd`` ou
        qualquer ancestral dele.
        """
        node = self._resolver.resolve(path, cwd)
        if not isinstance(node, Directory):
            raise NotDirectory(f"não é um diretório: {node.path} (use delete)")
        if node.parent is None:
            raise DirectoryBusy("o diretório raiz não pode ser removido")
        if cwd is not None and (node is cwd or node.is_ancestor_of(cwd)):
            raise DirectoryBusy(
                f"diretório em uso como diretório de trabalho: {node.path}"
            )
        if not node.is_empty():
            count = len(node.children)
            raise DirectoryNotEmpty(
                f"diretório não vazio: {node.path} "
                f"(contém {count} {'entrada' if count == 1 else 'entradas'})"
            )
        info = _directory_info(node)
        self._detach(node)
        self._publish("directory_removed", path=info.path, inode=info.inode)
        return info

    # --- arquivos ----------------------------------------------------------

    def create(self, path: str, size: int, *, cwd: Directory | None = None) -> FileInfo:
        """Cria um arquivo **sintético** de tamanho lógico ``size`` bytes."""
        require_non_negative_int(size, "tamanho")
        lookup = self._resolver.resolve_parent(path, cwd)
        self._ensure_valid_file_lookup(lookup)
        self._ensure_absent(lookup)
        file = File(
            self._allocate_inode(),
            lookup.name,
            lookup.directory,
            self._new_metadata(),
            size=size,
            content=None,
        )
        self._attach(file)
        info = _file_info(file)
        self._publish(
            "file_created",
            path=info.path,
            inode=info.inode,
            size=info.size,
            content_mode=info.content_mode.value,
        )
        return info

    def write_file(
        self, path: str, data: bytes, *, cwd: Directory | None = None
    ) -> tuple[FileInfo, int]:
        """Substitui o conteúdo de um arquivo existente.

        Devolve o novo estado e o tamanho anterior. O tamanho lógico passa a
        ser ``len(data)`` e o arquivo passa a ter conteúdo armazenado.
        """
        if not isinstance(data, bytes):
            raise TypeError("data deve ser bytes")
        file = self._resolve_file(path, cwd)
        previous_size = file.size
        file.content, file.size = data, len(data)
        file.metadata.modified_at = self._clock.now
        info = _file_info(file)
        self._publish(
            "file_written",
            path=info.path,
            inode=info.inode,
            previous_size=previous_size,
            size=info.size,
        )
        return info, previous_size

    def read_file(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Lê um arquivo e registra o evento de leitura."""
        info = _file_info(self._resolve_file(path, cwd))
        self._publish("file_read", path=info.path, inode=info.inode, size=info.size)
        return info

    def delete(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Remove um arquivo. Diretórios exigem ``rmdir``."""
        file = self._resolve_file(path, cwd, directory_hint="use rmdir")
        info = _file_info(file)
        self._detach(file)
        self._publish("file_deleted", path=info.path, inode=info.inode, size=info.size)
        return info

    # --- auxiliares --------------------------------------------------------

    def _mkdir_parents(self, path: str, cwd: Directory | None) -> MkdirResult:
        parsed = parse_path(path)
        node: Directory = self._root if parsed.absolute or cwd is None else cwd
        components = list(parsed.components)
        # Percorre a parte que já existe.
        while components:
            component = components[0]
            if component == CURRENT:
                components.pop(0)
                continue
            if component == PARENT:
                node = node.parent if node.parent is not None else node
                components.pop(0)
                continue
            child = node.child(component)
            if child is None:
                break
            if not isinstance(child, Directory):
                if len(components) == 1:
                    raise AlreadyExists(f"já existe e não é diretório: {child.path}")
                raise NotDirectory(f"não é um diretório: {child.path}")
            node = child
            components.pop(0)
        # O restante será criado; valida tudo antes de criar qualquer coisa.
        to_create = [c for c in components if c != CURRENT]
        if PARENT in to_create:
            raise InvalidPath(
                "mkdir -p: '..' depois de um diretório inexistente não é suportado"
            )
        created: list[str] = []
        for name in to_create:
            node = self._add_directory(node, name)
            created.append(node.path)
        return MkdirResult(_directory_info(node), tuple(created))

    def _resolve_file(
        self, path: str, cwd: Directory | None, *, directory_hint: str | None = None
    ) -> File:
        node = self._resolver.resolve(path, cwd)
        if isinstance(node, Directory):
            hint = f" ({directory_hint})" if directory_hint else ""
            raise IsDirectory(f"é um diretório: {node.path}{hint}")
        assert isinstance(node, File)
        return node

    @staticmethod
    def _ensure_absent(lookup: ParentLookup) -> None:
        existing = lookup.directory.child(lookup.name)
        if existing is not None:
            raise AlreadyExists(f"já existe: {existing.path}")

    @staticmethod
    def _ensure_valid_file_lookup(lookup: ParentLookup) -> None:
        if lookup.trailing_slash:
            raise InvalidPath(
                f"caminho de arquivo não pode terminar com '/': {lookup.name}/"
            )

    def _add_directory(self, parent: Directory, name: str) -> Directory:
        directory = Directory(
            self._allocate_inode(), name, parent, self._new_metadata()
        )
        self._attach(directory)
        self._publish("directory_created", path=directory.path, inode=directory.inode)
        return directory

    def _attach(self, node: FileSystemNode) -> None:
        assert node.parent is not None
        node.parent._attach(node)
        node.parent.metadata.modified_at = self._clock.now

    def _detach(self, node: FileSystemNode) -> None:
        parent = node.parent
        assert parent is not None
        parent._detach(node.name)
        parent.metadata.modified_at = self._clock.now
        node.parent = None

    def _allocate_inode(self) -> int:
        inode = self._next_inode
        self._next_inode += 1
        return inode

    def _new_metadata(self) -> NodeMetadata:
        now = self._clock.now
        return NodeMetadata(created_at=now, modified_at=now)

    def _publish(self, kind: str, **data: object) -> None:
        self._events.publish(EVENT_SOURCE, kind, **data)


# --- funções puras de leitura ------------------------------------------------


def _walk(directory: Directory) -> list[FileSystemNode]:
    nodes: list[FileSystemNode] = [directory]
    for child in directory.children.values():
        if isinstance(child, Directory):
            nodes.extend(_walk(child))
        else:
            nodes.append(child)
    return nodes


def _sort_key(node: FileSystemNode) -> tuple[str, str]:
    return (node.name.casefold(), node.name)


def _tree_entry(node: FileSystemNode) -> TreeEntry:
    if isinstance(node, Directory):
        children = tuple(
            _tree_entry(child)
            for child in sorted(node.children.values(), key=_sort_key)
        )
        return TreeEntry(node.name, node.path, True, None, children)
    assert isinstance(node, File)
    return TreeEntry(node.name, node.path, False, node.size, ())


def _file_info(file: File) -> FileInfo:
    return FileInfo(
        path=file.path,
        inode=file.inode,
        size=file.size,
        content=file.content,
        content_mode=file.content_mode,
        created_at=file.metadata.created_at,
        modified_at=file.metadata.modified_at,
    )


def _directory_info(directory: Directory) -> DirectoryInfo:
    return DirectoryInfo(
        path=directory.path,
        inode=directory.inode,
        entries=len(directory.children),
        created_at=directory.metadata.created_at,
        modified_at=directory.metadata.modified_at,
    )


def _info(node: FileSystemNode) -> FileInfo | DirectoryInfo:
    if isinstance(node, Directory):
        return _directory_info(node)
    assert isinstance(node, File)
    return _file_info(node)
