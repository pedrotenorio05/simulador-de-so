"""Operações do sistema de arquivos.

:class:`FileSystemService` é o único ponto que altera a árvore e o disco.
Cada operação segue a mesma disciplina: **resolver e validar tudo primeiro,
alterar depois**. A estratégia de alocação verifica o espaço antes de tocar
em qualquer bloco. Por isso uma operação que falha nunca deixa árvore ou
disco parcialmente modificados.

O conteúdo dos arquivos fica nos blocos do disco simulado (fonte única). Um
arquivo **sintético** (criado com ``create``) ocupa blocos e registra quantos
bytes de cada um são válidos, mas não tem bytes reais; um arquivo
**armazenado** (após ``write_file``) tem seus bytes gravados nos blocos.

Os resultados são instantâneos imutáveis (``FileInfo``, ``DirectoryInfo``,
``TreeEntry``), para que a interface não acesse os nós internos. Cada
alteração e cada leitura publicam um evento ``fs/...`` com os blocos
envolvidos — é por esses eventos que a etapa de E/S vai observar o FS.
"""

from collections.abc import Callable
from dataclasses import dataclass

from simulador_so.config import FileSystemConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    AlreadyExists,
    AuthenticationRequired,
    DirectoryBusy,
    DirectoryNotEmpty,
    InvalidArgument,
    InvalidPath,
    IsDirectory,
    NotDirectory,
    PermissionDenied,
)
from simulador_so.domain.events import EventBus
from simulador_so.domain.validation import require_non_negative_int
from simulador_so.filesystem.allocation import (
    AllocatedFile,
    AllocationStrategy,
    Extent,
    ExternalFragmentation,
    block_layout,
    build_strategy,
)
from simulador_so.filesystem.block_device import BlockDevice
from simulador_so.filesystem.diagnostics import (
    DiskReport,
    build_disk_report,
    file_allocation,
    find_allocation_inconsistencies,
    find_tree_inconsistencies,
    iter_files,
)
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
from simulador_so.security.permissions import (
    KERNEL,
    Credentials,
    Permission,
    decide,
    format_mode,
)

EVENT_SOURCE = "fs"

CredentialsProvider = Callable[[], Credentials | None]
"""Fornece as credenciais de quem está operando (``None``: ninguém autenticado)."""


@dataclass(frozen=True, slots=True)
class FileInfo:
    path: str
    inode: int
    size: int
    content: bytes | None
    content_mode: ContentMode
    data_blocks: tuple[int, ...]
    overhead_blocks: tuple[int, ...]
    allocated_bytes: int
    last_block_bytes: int
    internal_fragmentation: int
    created_at: int
    modified_at: int
    owner: int = 0
    group: int = 0
    mode: int = 0o644


@dataclass(frozen=True, slots=True)
class DirectoryInfo:
    path: str
    inode: int
    entries: int
    created_at: int
    modified_at: int
    owner: int = 0
    group: int = 0
    mode: int = 0o755


@dataclass(frozen=True, slots=True)
class MkdirResult:
    """Diretório-alvo e os diretórios efetivamente criados (vazio com ``-p``
    quando tudo já existia)."""

    target: DirectoryInfo
    created: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TreeEntry:
    """Nó de uma listagem em árvore; ``size`` é ``None`` para diretórios.

    ``denied`` indica um diretório que quem lista não pode ler nem atravessar:
    suas entradas não são mostradas.
    """

    name: str
    path: str
    is_directory: bool
    size: int | None
    children: tuple["TreeEntry", ...]
    owner: int = 0
    group: int = 0
    mode: int = 0o755
    denied: bool = False


@dataclass(frozen=True, slots=True)
class MovedFile:
    path: str
    old_blocks: tuple[int, ...]
    new_blocks: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class CompactionResult:
    """Arquivos movidos e a fragmentação externa antes e depois."""

    moved: tuple[MovedFile, ...]
    before: ExternalFragmentation
    after: ExternalFragmentation

    @property
    def blocks_moved(self) -> int:
        return sum(
            sum(
                1
                for old, new in zip(m.old_blocks, m.new_blocks, strict=True)
                if old != new
            )
            for m in self.moved
        )


@dataclass(frozen=True, slots=True)
class FileSystemStatus:
    directories: int
    files: int
    synthetic_files: int
    stored_files: int
    logical_bytes: int


class FileSystemService:
    """Árvore de diretórios e arquivos sobre um disco de blocos simulado."""

    def __init__(
        self,
        clock: SimulationClock,
        events: EventBus,
        config: FileSystemConfig | None = None,
        credentials: CredentialsProvider | None = None,
    ) -> None:
        self._clock = clock
        self._events = events
        self._credentials: CredentialsProvider = credentials or (lambda: KERNEL)
        self._reset(config if config is not None else FileSystemConfig())

    def _reset(self, config: FileSystemConfig) -> None:
        self._config = config
        self._device = BlockDevice(config)
        self._allocator = build_strategy(config.allocation, self._device)
        self._next_inode = 1
        self._root = Directory(self._take_inode(), "", None, self._new_metadata())
        self._resolver = PathResolver(self._root)

    def format(self, config: FileSystemConfig) -> None:
        """Recria o sistema de arquivos vazio com a geometria informada.

        Apaga todos os arquivos e diretórios, como um ``mkfs``. Exige
        privilégio administrativo.
        """
        self._require_admin(self._current(), "formatar o sistema de arquivos")
        self._reset(config)
        self._publish(
            "formatted",
            block_size=config.block_size,
            total_blocks=config.total_blocks,
            reserved_blocks=config.reserved_blocks,
            allocation=config.allocation.value,
        )

    def compact(self) -> CompactionResult:
        """Compacta o disco, se a estratégia em uso permitir.

        Na alocação contígua, os arquivos são deslocados para o início do
        disco e o inode de cada arquivo movido passa a apontar para o novo
        primeiro bloco. Na indexada, lança ``CompactionNotApplicable``. Exige
        privilégio administrativo.
        """
        self._require_admin(self._current(), "compactar o disco")
        before = self._allocator.external_fragmentation()
        files = {file.inode: file for file in iter_files(self._root)}
        moves = self._allocator.compact(
            [AllocatedFile(f.inode, f.extent, f.size) for f in files.values()]
        )
        moved: list[MovedFile] = []
        for move in moves:
            file = files[move.owner]
            file.extent = move.new_extent
            moved.append(MovedFile(file.path, move.old_blocks, move.new_blocks))
        result = CompactionResult(
            tuple(moved), before, self._allocator.external_fragmentation()
        )
        self._publish(
            "compacted",
            moves=tuple((m.path, m.old_blocks, m.new_blocks) for m in result.moved),
            blocks_moved=result.blocks_moved,
        )
        return result

    # --- consultas ---------------------------------------------------------

    @property
    def root(self) -> Directory:
        return self._root

    @property
    def config(self) -> FileSystemConfig:
        return self._config

    @property
    def device(self) -> BlockDevice:
        return self._device

    @property
    def allocator(self) -> AllocationStrategy:
        return self._allocator

    def resolve(self, path: str, cwd: Directory | None = None) -> FileSystemNode:
        """Nó apontado por ``path``, exigindo travessia (``x``) no caminho.

        Para uso de outros serviços, somente leitura.
        """
        return self._resolver.resolve(path, cwd, self._traverse(self._current()))

    def resolve_directory(self, path: str, cwd: Directory | None = None) -> Directory:
        return self._resolver.resolve_directory(
            path, cwd, self._traverse(self._current())
        )

    def enter_directory(self, path: str, cwd: Directory | None = None) -> Directory:
        """Diretório para o qual a sessão pode mudar (exige ``x`` nele)."""
        credentials = self._current()
        directory = self._resolver.resolve_directory(
            path, cwd, self._traverse(credentials)
        )
        self._require(directory, Permission.EXECUTE, credentials)
        return directory

    def stat(
        self, path: str, *, cwd: Directory | None = None
    ) -> "FileInfo | DirectoryInfo":
        """Metadados e alocação, sem ler o conteúdo (não gera evento)."""
        node = self.resolve(path, cwd)
        if isinstance(node, Directory):
            return _directory_info(node)
        assert isinstance(node, File)
        return self._file_info(node, with_content=False)

    def tree(self, path: str = CURRENT, *, cwd: Directory | None = None) -> TreeEntry:
        """Subárvore a partir de ``path``, com entradas em ordem alfabética.

        Listar um diretório exige leitura (``r``) nele. Subdiretórios que quem
        lista não pode ler e atravessar aparecem sem suas entradas.
        """
        credentials = self._current()
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
        if isinstance(node, Directory):
            self._require(node, Permission.READ, credentials)
        return _tree_entry(node, credentials, root=True)

    def status(self) -> FileSystemStatus:
        self._require_admin(self._current(), "consultar o estado do disco")
        directories = files = synthetic = logical = 0
        for node in _walk(self._root):
            if isinstance(node, Directory):
                directories += 1
                continue
            assert isinstance(node, File)
            files += 1
            logical += node.size
            synthetic += node.content_mode is ContentMode.SYNTHETIC
        return FileSystemStatus(
            directories=directories,
            files=files,
            synthetic_files=synthetic,
            stored_files=files - synthetic,
            logical_bytes=logical,
        )

    def disk_report(self) -> DiskReport:
        self._require_admin(self._current(), "consultar o estado do disco")
        return build_disk_report(self._root, self._allocator)

    def verify_integrity(self) -> list[str]:
        """Inconsistências da árvore e do disco; lista vazia se tudo é íntegro."""
        return find_tree_inconsistencies(self._root) + find_allocation_inconsistencies(
            self._root, self._allocator
        )

    # --- diretórios --------------------------------------------------------

    def mkdir(
        self, path: str, *, cwd: Directory | None = None, parents: bool = False
    ) -> MkdirResult:
        """Cria um diretório; com ``parents=True``, cria também os ancestrais
        ausentes e não falha se o diretório já existir (``mkdir -p``).

        Diretórios não ocupam blocos de dados: suas entradas fazem parte dos
        metadados guardados, de forma abstrata, nos blocos reservados.
        """
        credentials = self._current()
        if parents:
            return self._mkdir_parents(path, cwd, credentials)
        lookup = self._resolver.resolve_parent(path, cwd, self._traverse(credentials))
        self._ensure_absent(lookup)
        self._require_entry_change(lookup.directory, credentials)
        directory = self._add_directory(lookup.directory, lookup.name, credentials)
        return MkdirResult(_directory_info(directory), (directory.path,))

    def rmdir(self, path: str, *, cwd: Directory | None = None) -> DirectoryInfo:
        """Remove um diretório vazio.

        A raiz não pode ser removida, nem o diretório de trabalho ``cwd`` ou
        qualquer ancestral dele. Exige ``w`` e ``x`` no diretório pai.
        """
        credentials = self._current()
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
        if not isinstance(node, Directory):
            raise NotDirectory(f"não é um diretório: {node.path} (use delete)")
        if node.parent is None:
            raise DirectoryBusy("o diretório raiz não pode ser removido")
        self._require_entry_change(node.parent, credentials)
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
        """Cria um arquivo **sintético** de ``size`` bytes e aloca seus blocos."""
        require_non_negative_int(size, "tamanho")
        credentials = self._current()
        lookup = self._resolver.resolve_parent(path, cwd, self._traverse(credentials))
        self._ensure_valid_file_lookup(lookup)
        self._ensure_absent(lookup)
        self._require_entry_change(lookup.directory, credentials)
        inode = self._next_inode  # só é consumido se a alocação der certo
        extent = self._allocator.resize(inode, Extent(), 0, size)
        self._take_inode()
        file = File(
            inode,
            lookup.name,
            lookup.directory,
            self._new_metadata(),
            size=size,
            content_mode=ContentMode.SYNTHETIC,
            extent=extent,
        )
        file.owner, file.group = credentials.uid, credentials.gid
        self._write_blocks(file, None)
        self._attach(file)
        info = self._file_info(file, with_content=False)
        self._publish_file_event("file_created", info)
        return info

    def write_file(
        self, path: str, data: bytes, *, cwd: Directory | None = None
    ) -> tuple[FileInfo, int]:
        """Substitui o conteúdo de um arquivo existente e realoca seus blocos.

        Devolve o novo estado e o tamanho anterior. O tamanho lógico passa a
        ser ``len(data)`` e o arquivo passa a ter conteúdo armazenado. Se
        faltar espaço, nada muda: nem o conteúdo antigo é perdido.
        """
        if not isinstance(data, bytes):
            raise TypeError("data deve ser bytes")
        credentials = self._current()
        file = self._resolve_file(path, cwd, credentials)
        self._require(file, Permission.WRITE, credentials)
        previous_size = file.size
        file.extent = self._allocator.resize(
            file.inode, file.extent, file.size, len(data)
        )
        file.size = len(data)
        file.content_mode = ContentMode.STORED
        self._write_blocks(file, data)
        file.metadata.modified_at = self._clock.now
        info = self._file_info(file, with_content=True)
        self._publish_file_event("file_written", info, previous_size=previous_size)
        return info, previous_size

    def read_file(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Lê um arquivo a partir dos seus blocos e registra o evento de leitura."""
        credentials = self._current()
        file = self._resolve_file(path, cwd, credentials)
        self._require(file, Permission.READ, credentials)
        info = self._file_info(file, with_content=True)
        self._publish_file_event("file_read", info)
        return info

    def delete(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Remove um arquivo e libera seus blocos (exige ``w`` e ``x`` no pai)."""
        credentials = self._current()
        file = self._resolve_file(path, cwd, credentials, directory_hint="use rmdir")
        assert file.parent is not None
        self._require_entry_change(file.parent, credentials)
        info = self._file_info(file, with_content=False)
        self._allocator.release(file.inode, file.extent, file.size)
        file.extent = Extent()
        self._detach(file)
        self._publish_file_event("file_deleted", info)
        return info

    # --- permissões ----------------------------------------------------------

    def chmod(self, path: str, mode: int, *, cwd: Directory | None = None) -> int:
        """Altera os bits rwx; só o dono ou um administrador. Devolve o modo antigo."""
        if (
            isinstance(mode, bool)
            or not isinstance(mode, int)
            or not 0 <= mode <= 0o777
        ):
            raise InvalidArgument(f"modo inválido: {mode!r}")
        credentials = self._current()
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
        if not (credentials.is_admin or credentials.uid == node.owner):
            self._deny(
                node,
                credentials,
                "somente o dono ou um administrador pode alterar as permissões",
            )
        previous, node.mode = node.mode, mode
        self._publish("mode_changed", path=node.path, previous=previous, mode=mode)
        return previous

    def chown(
        self,
        path: str,
        owner: int | None = None,
        group: int | None = None,
        *,
        cwd: Directory | None = None,
    ) -> tuple[int, int]:
        """Altera dono e/ou grupo; exige privilégio administrativo."""
        credentials = self._current()
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
        self._require_admin(credentials, f"alterar o dono de {node.path}")
        previous = (node.owner, node.group)
        if owner is not None:
            node.owner = owner
        if group is not None:
            node.group = group
        self._publish(
            "owner_changed", path=node.path, owner=node.owner, group=node.group
        )
        return previous

    def _current(self) -> Credentials:
        credentials = self._credentials()
        if credentials is None:
            raise AuthenticationRequired(
                "nenhum usuário autenticado na sessão (use login)"
            )
        return credentials

    def _traverse(self, credentials: Credentials) -> Callable[[Directory], None]:
        def check(directory: Directory) -> None:
            self._require(directory, Permission.EXECUTE, credentials)

        return check

    def _require(
        self, node: FileSystemNode, wanted: Permission, credentials: Credentials
    ) -> None:
        decision = decide(credentials, node.owner, node.group, node.mode, wanted)
        if not decision.allowed:
            mode = format_mode(node.mode, directory=isinstance(node, Directory))
            self._deny(
                node,
                credentials,
                f"{credentials.name} não tem permissão de {wanted.label} em "
                f"{node.path} (classe aplicada: {decision.access_class.value}; "
                f"modo {mode})",
                permission=wanted.label,
            )

    def _require_entry_change(
        self, directory: Directory, credentials: Credentials
    ) -> None:
        """Criar ou remover uma entrada exige ``w`` e ``x`` no diretório."""
        self._require(directory, Permission.WRITE | Permission.EXECUTE, credentials)

    def _require_admin(self, credentials: Credentials, action: str) -> None:
        if not credentials.is_admin:
            self._events.publish(
                EVENT_SOURCE,
                "access_denied",
                path="",
                uid=credentials.uid,
                user=credentials.name,
                reason=f"{action} exige privilégio administrativo",
            )
            raise PermissionDenied(
                f"permissão negada: {action} exige privilégio administrativo"
            )

    def _deny(
        self,
        node: FileSystemNode,
        credentials: Credentials,
        reason: str,
        *,
        permission: str = "",
    ) -> None:
        self._events.publish(
            EVENT_SOURCE,
            "access_denied",
            path=node.path,
            uid=credentials.uid,
            user=credentials.name,
            permission=permission,
            reason=reason,
        )
        raise PermissionDenied(f"permissão negada: {reason}")

    # --- auxiliares --------------------------------------------------------

    def _write_blocks(self, file: File, data: bytes | None) -> None:
        """Grava o conteúdo (ou só os bytes válidos, se sintético) nos blocos."""
        block_size = self._device.block_size
        blocks = self._allocator.data_blocks(file.extent, file.size)
        for position, (block, used) in enumerate(
            zip(blocks, block_layout(file.size, block_size), strict=True)
        ):
            chunk = None
            if data is not None:
                chunk = data[position * block_size : position * block_size + used]
            self._device._store(block, file.inode, used, chunk)

    def _read_content(self, file: File) -> bytes | None:
        if file.content_mode is ContentMode.SYNTHETIC:
            return None
        blocks = self._allocator.data_blocks(file.extent, file.size)
        return b"".join(self._device.read(block) or b"" for block in blocks)

    def _file_info(self, file: File, *, with_content: bool) -> FileInfo:
        allocation = file_allocation(file, self._allocator)
        return FileInfo(
            path=file.path,
            inode=file.inode,
            size=file.size,
            content=self._read_content(file) if with_content else None,
            content_mode=file.content_mode,
            data_blocks=allocation.data_blocks,
            overhead_blocks=allocation.overhead_blocks,
            allocated_bytes=allocation.allocated_bytes,
            last_block_bytes=allocation.last_block_bytes,
            internal_fragmentation=allocation.internal_fragmentation,
            created_at=file.metadata.created_at,
            modified_at=file.metadata.modified_at,
            owner=file.owner,
            group=file.group,
            mode=file.mode,
        )

    def _mkdir_parents(
        self, path: str, cwd: Directory | None, credentials: Credentials
    ) -> MkdirResult:
        parsed = parse_path(path)
        node: Directory = self._root if parsed.absolute or cwd is None else cwd
        components = list(parsed.components)
        # Percorre a parte que já existe.
        while components:
            self._require(node, Permission.EXECUTE, credentials)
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
        if to_create:
            self._require_entry_change(node, credentials)
        created: list[str] = []
        for name in to_create:
            node = self._add_directory(node, name, credentials)
            created.append(node.path)
        return MkdirResult(_directory_info(node), tuple(created))

    def _resolve_file(
        self,
        path: str,
        cwd: Directory | None,
        credentials: Credentials,
        *,
        directory_hint: str | None = None,
    ) -> File:
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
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

    def _add_directory(
        self, parent: Directory, name: str, credentials: Credentials
    ) -> Directory:
        directory = Directory(self._take_inode(), name, parent, self._new_metadata())
        directory.owner, directory.group = credentials.uid, credentials.gid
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

    def _take_inode(self) -> int:
        inode = self._next_inode
        self._next_inode += 1
        return inode

    def _new_metadata(self) -> NodeMetadata:
        now = self._clock.now
        return NodeMetadata(created_at=now, modified_at=now)

    def _publish_file_event(self, kind: str, info: FileInfo, **extra: object) -> None:
        self._publish(
            kind,
            path=info.path,
            inode=info.inode,
            size=info.size,
            content_mode=info.content_mode.value,
            data_blocks=info.data_blocks,
            overhead_blocks=info.overhead_blocks,
            **extra,
        )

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


def _tree_entry(
    node: FileSystemNode, credentials: Credentials, *, root: bool = False
) -> TreeEntry:
    if isinstance(node, File):
        return TreeEntry(
            node.name,
            node.path,
            False,
            node.size,
            (),
            node.owner,
            node.group,
            node.mode,
        )
    assert isinstance(node, Directory)
    wanted = Permission.READ | Permission.EXECUTE
    allowed = (
        root or decide(credentials, node.owner, node.group, node.mode, wanted).allowed
    )
    children: tuple[TreeEntry, ...] = ()
    if allowed:
        children = tuple(
            _tree_entry(child, credentials)
            for child in sorted(node.children.values(), key=_sort_key)
        )
    return TreeEntry(
        node.name,
        node.path,
        True,
        None,
        children,
        node.owner,
        node.group,
        node.mode,
        denied=not allowed,
    )


def _directory_info(directory: Directory) -> DirectoryInfo:
    return DirectoryInfo(
        path=directory.path,
        inode=directory.inode,
        entries=len(directory.children),
        created_at=directory.metadata.created_at,
        modified_at=directory.metadata.modified_at,
        owner=directory.owner,
        group=directory.group,
        mode=directory.mode,
    )
