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
from typing import Protocol

from simulador_so.config import FileSystemConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    AlreadyExists,
    AuthenticationRequired,
    CorruptedBlock,
    DirectoryBusy,
    DirectoryNotEmpty,
    InvalidArgument,
    InvalidPath,
    IsDirectory,
    NotDirectory,
    NotFound,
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
from simulador_so.filesystem.block_device import BlockDevice, BlockInfo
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
    Acl,
    Credentials,
    Permission,
    decide,
    format_bits,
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
    encrypted: bool = False
    stored_size: int = 0
    """Bytes gravados nos blocos (com a cifra, inclui nonce e etiqueta)."""
    acl: bool = False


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
    acl: bool = False


@dataclass(frozen=True, slots=True)
class MkdirResult:
    """Diretório-alvo e os diretórios efetivamente criados (vazio com ``-p``
    quando tudo já existia)."""

    target: DirectoryInfo
    created: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MoveResult:
    """Caminho antes e depois de um ``mv``; o inode e os blocos não mudam."""

    source: str
    destination: str
    inode: int
    directory: bool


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
    encrypted: bool = False
    acl: bool = False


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


class ContentCipher(Protocol):
    """Cifra autenticada usada para o conteúdo de arquivos cifrados.

    Implementada por :class:`simulador_so.security.encryption.KeyStore`; o
    FS só conhece esta interface, e as chaves nunca passam por ele.
    """

    overhead: int

    def create_key(self, inode: int) -> None: ...

    def forget(self, inode: int) -> None: ...

    def clear(self) -> None: ...

    def encrypt(self, inode: int, plaintext: bytes) -> bytes: ...

    def decrypt(self, inode: int, blob: bytes) -> bytes: ...


class FileSystemService:
    """Árvore de diretórios e arquivos sobre um disco de blocos simulado."""

    def __init__(
        self,
        clock: SimulationClock,
        events: EventBus,
        config: FileSystemConfig | None = None,
        credentials: CredentialsProvider | None = None,
        cipher: ContentCipher | None = None,
    ) -> None:
        self._clock = clock
        self._events = events
        self._credentials: CredentialsProvider = credentials or (lambda: KERNEL)
        self._cipher = cipher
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
        if self._cipher is not None:
            self._cipher.clear()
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
            logical += node.logical_size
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
        previous_size = file.logical_size
        stored = self._seal(file, data) if file.encrypted else data
        self._store_content(file, stored)
        file.metadata.modified_at = self._clock.now
        info = self._file_info(file, with_content=True)
        self._publish_file_event("file_written", info, previous_size=previous_size)
        return info, previous_size

    def read_file(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Lê um arquivo a partir dos seus blocos e registra o evento de leitura.

        Cada bloco é conferido com o próprio CRC32 (``CorruptedBlock`` se não
        conferir) e, num arquivo cifrado, o conteúdo é decifrado e
        autenticado (``DecryptionFailed`` se a etiqueta não conferir).
        """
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
        if file.encrypted and self._cipher is not None:
            self._cipher.forget(file.inode)  # crypto-shredding
        self._detach(file)
        self._publish_file_event("file_deleted", info)
        return info

    # --- renomear e mover ------------------------------------------------------

    def move(
        self, source: str, destination: str, *, cwd: Directory | None = None
    ) -> MoveResult:
        """Renomeia ou move um arquivo ou diretório (``mv``).

        Se ``destination`` for um diretório existente, a entrada vai para
        dentro dele com o mesmo nome; senão, ``destination`` é o novo caminho.
        Só a entrada de diretório muda: o inode, os blocos, o conteúdo, a
        chave de cifra e o dono continuam os mesmos.

        Exige ``w`` e ``x`` no diretório de origem e no de destino. Não
        sobrescreve uma entrada existente, não move a raiz e não move um
        diretório para dentro dele mesmo.
        """
        credentials = self._current()
        traverse = self._traverse(credentials)
        node = self._resolver.resolve(source, cwd, traverse)
        if node.parent is None:
            raise DirectoryBusy("o diretório raiz não pode ser movido")
        try:
            existing: FileSystemNode | None = self._resolver.resolve(
                destination, cwd, traverse
            )
        except NotFound:
            existing = None
        if existing is node:
            raise InvalidArgument(f"origem e destino são o mesmo: {node.path}")
        if isinstance(existing, Directory):
            target, name = existing, node.name
            clash = target.child(name)
            if clash is node:
                raise InvalidArgument(f"origem e destino são o mesmo: {node.path}")
            if clash is not None:
                raise AlreadyExists(f"já existe: {clash.path} (mv não sobrescreve)")
        elif existing is not None:
            raise AlreadyExists(f"já existe: {existing.path} (mv não sobrescreve)")
        else:
            lookup = self._resolver.resolve_parent(destination, cwd, traverse)
            if isinstance(node, File):
                self._ensure_valid_file_lookup(lookup)
            target, name = lookup.directory, lookup.name
        if isinstance(node, Directory) and (
            target is node or node.is_ancestor_of(target)
        ):
            raise InvalidArgument(
                f"não é possível mover {node.path} para dentro dele mesmo"
            )
        self._require_entry_change(node.parent, credentials)
        self._require_entry_change(target, credentials)
        previous = node.path
        self._detach(node)
        node.name, node.parent = name, target
        self._attach(node)
        result = MoveResult(
            previous, node.path, node.inode, isinstance(node, Directory)
        )
        self._publish(
            "node_moved", path=result.destination, previous=previous, inode=node.inode
        )
        return result

    # --- criptografia ---------------------------------------------------------

    def encrypt_file(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Passa a guardar o arquivo cifrado (dono ou administrador).

        O conteúdo em claro é lido, cifrado e gravado de novo, realocando os
        blocos para o tamanho do ciphertext. Se faltar espaço, nada muda.
        """
        cipher = self._require_cipher()
        credentials = self._current()
        file = self._resolve_file(path, cwd, credentials)
        self._require_owner(file, credentials, "cifrar")
        if file.encrypted:
            raise InvalidArgument(f"{file.path} já está cifrado")
        if file.content_mode is ContentMode.SYNTHETIC:
            raise InvalidArgument(
                f"{file.path} é sintético (sem conteúdo real); grave-o com "
                "write_file antes de cifrar"
            )
        plaintext = self._read_content(file)
        assert plaintext is not None
        cipher.create_key(file.inode)
        try:
            blob = cipher.encrypt(file.inode, plaintext)
            self._store_content(file, blob, overhead=cipher.overhead)
        except Exception:
            cipher.forget(file.inode)
            raise
        info = self._file_info(file, with_content=False)
        self._publish_file_event("file_encrypted", info)
        return info

    def decrypt_file(self, path: str, *, cwd: Directory | None = None) -> FileInfo:
        """Volta a guardar o arquivo em claro e descarta a chave."""
        cipher = self._require_cipher()
        credentials = self._current()
        file = self._resolve_file(path, cwd, credentials)
        self._require_owner(file, credentials, "decifrar")
        if not file.encrypted:
            raise InvalidArgument(f"{file.path} não está cifrado")
        plaintext = self._read_content(file)
        assert plaintext is not None
        self._store_content(file, plaintext, overhead=0)
        cipher.forget(file.inode)
        info = self._file_info(file, with_content=False)
        self._publish_file_event("file_decrypted", info)
        return info

    # --- blocos brutos (administração) ---------------------------------------

    def inspect_block(self, index: int) -> BlockInfo:
        """Conteúdo bruto de um bloco, como está no disco. Exige administrador."""
        self._require_admin(self._current(), "inspecionar blocos brutos")
        return self._device.info(index)

    def search_blocks(self, needle: bytes) -> list[int]:
        """Blocos cujo conteúdo bruto contém ``needle``. Exige administrador.

        Procura também ocorrências que atravessam o limite entre dois blocos
        consecutivos de um mesmo arquivo.
        """
        self._require_admin(self._current(), "inspecionar blocos brutos")
        if not needle:
            raise InvalidArgument("informe um texto não vazio")
        found: set[int] = set()
        for block in self._device.blocks():
            if block.data is not None and needle in block.data:
                found.add(block.index)
        for file in iter_files(self._root):
            blocks = self._allocator.data_blocks(file.extent, file.size)
            raw = b"".join(self._device.read(b) or b"" for b in blocks)
            start = raw.find(needle)
            while start != -1:
                found.update(_blocks_spanning(start, len(needle), blocks, self._device))
                start = raw.find(needle, start + 1)
        return sorted(found)

    def corrupt_block(self, index: int, offset: int = 0) -> BlockInfo:
        """Inverte um bit sem atualizar o CRC (corrupção acidental). Admin."""
        self._require_admin(self._current(), "corromper blocos do disco")
        self._device._flip_bit(index, offset)
        self._publish("block_corrupted", block=index, offset=offset)
        return self._device.info(index)

    def tamper_block(
        self, index: int, offset: int, data: bytes | None = None
    ) -> BlockInfo:
        """Sobrescreve bytes **e** recalcula o CRC (adulteração). Admin.

        Sem ``data``, inverte todos os bits do byte em ``offset``: a mudança
        é garantida, mesmo sem conhecer o conteúdo (útil em ciphertext).
        """
        self._require_admin(self._current(), "adulterar blocos do disco")
        if data is None:
            current = self._device.read(index) or b""
            if not 0 <= offset < len(current):
                raise InvalidArgument(
                    f"byte {offset} fora dos {len(current)} bytes válidos do "
                    f"bloco {index}"
                )
            data = bytes([current[offset] ^ 0xFF])
        self._device._overwrite(index, offset, data)
        self._publish("block_tampered", block=index, offset=offset, length=len(data))
        return self._device.info(index)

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

    # --- ACL ------------------------------------------------------------------

    def get_acl(self, path: str, *, cwd: Directory | None = None) -> FileSystemNode:
        """Nó com dono, grupo, modo e ACL (como ``getfacl``; exige só travessia)."""
        return self.resolve(path, cwd)

    def set_acl_entry(
        self,
        path: str,
        kind: str,
        principal: int,
        bits: int,
        *,
        cwd: Directory | None = None,
    ) -> Acl:
        """Define a entrada de um usuário (``kind="user"``) ou grupo nomeado e
        recalcula a máscara (só o dono ou um administrador)."""
        node = self._acl_target(path, kind, cwd)
        return self._replace_acl(
            node, node.acl.with_entry(kind, principal, bits, (node.mode >> 3) & 0o7)
        )

    def remove_acl_entry(
        self, path: str, kind: str, principal: int, *, cwd: Directory | None = None
    ) -> Acl:
        node = self._acl_target(path, kind, cwd)
        return self._replace_acl(
            node, node.acl.without_entry(kind, principal, (node.mode >> 3) & 0o7)
        )

    def set_acl_mask(
        self, path: str, bits: int, *, cwd: Directory | None = None
    ) -> Acl:
        """Restringe a máscara: limita usuários nomeados e toda a classe de grupo."""
        node = self._acl_target(path, "mask", cwd)
        return self._replace_acl(node, node.acl.with_mask(bits))

    def clear_acl(self, path: str, *, cwd: Directory | None = None) -> Acl:
        """Remove a ACL inteira; voltam a valer só os bits rwx."""
        node = self._acl_target(path, "mask", cwd)
        return self._replace_acl(node, Acl())

    def _acl_target(
        self, path: str, kind: str, cwd: Directory | None
    ) -> FileSystemNode:
        if kind not in ("user", "group", "mask"):
            raise InvalidArgument(f"tipo de entrada de ACL inválido: {kind!r}")
        credentials = self._current()
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
        self._require_owner(node, credentials, "alterar a ACL de")
        return node

    def _replace_acl(self, node: FileSystemNode, acl: Acl) -> Acl:
        node.acl = acl
        self._publish(
            "acl_changed",
            path=node.path,
            users=len(acl.users),
            groups=len(acl.groups),
            mask=acl.mask,
        )
        return acl

    def chown(
        self,
        path: str,
        owner: int | None = None,
        group: int | None = None,
        *,
        cwd: Directory | None = None,
    ) -> tuple[int, int]:
        """Altera dono e/ou grupo.

        Mudar o dono exige privilégio administrativo. Mudar só o grupo é
        permitido também ao dono, para um grupo do qual ele faça parte
        (como no POSIX).
        """
        credentials = self._current()
        node = self._resolver.resolve(path, cwd, self._traverse(credentials))
        if owner is not None or credentials.is_admin:
            self._require_admin(credentials, f"alterar o dono de {node.path}")
        elif group is not None:
            if credentials.uid != node.owner:
                self._deny(
                    node,
                    credentials,
                    f"{credentials.name} não pode alterar o grupo de {node.path}: "
                    "só o dono ou um administrador",
                    permission="dono",
                )
            if group not in credentials.groups:
                self._deny(
                    node,
                    credentials,
                    f"{credentials.name} não pertence ao grupo de destino; o dono "
                    "só pode escolher um grupo do qual faz parte",
                    permission="grupo",
                )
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
        decision = decide(
            credentials, node.owner, node.group, node.mode, wanted, node.acl
        )
        if not decision.allowed:
            mode = format_mode(
                node.mode, directory=isinstance(node, Directory), acl=not node.acl.empty
            )
            mask = "" if node.acl.empty else f"; máscara {format_bits(node.acl.mask)}"
            self._deny(
                node,
                credentials,
                f"{credentials.name} não tem permissão de {wanted.label} em "
                f"{node.path} (classe aplicada: {decision.access_class.value}; "
                f"modo {mode}{mask})",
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
        parts: list[bytes] = []
        for block in blocks:
            info = self._device.info(block)
            if not info.checksum_ok:
                raise CorruptedBlock(
                    f"bloco {block} de {file.path} está corrompido: o CRC32 gravado "
                    "não confere com os bytes (leitura recusada)"
                )
            parts.append(info.data or b"")
        raw = b"".join(parts)
        if file.encrypted:
            return self._require_cipher().decrypt(file.inode, raw)
        return raw

    def _seal(self, file: File, data: bytes) -> bytes:
        return self._require_cipher().encrypt(file.inode, data)

    def _store_content(
        self, file: File, stored: bytes, *, overhead: int | None = None
    ) -> None:
        """Realoca os blocos para ``stored`` e grava; se faltar espaço, nada muda."""
        file.extent = self._allocator.resize(
            file.inode, file.extent, file.size, len(stored)
        )
        file.size = len(stored)
        if overhead is not None:
            file.cipher_overhead = overhead
        file.content_mode = ContentMode.STORED
        self._write_blocks(file, stored)

    def _require_cipher(self) -> ContentCipher:
        if self._cipher is None:
            raise InvalidArgument("criptografia indisponível neste sistema de arquivos")
        return self._cipher

    def _require_owner(
        self, node: FileSystemNode, credentials: Credentials, action: str
    ) -> None:
        if credentials.is_admin or credentials.uid == node.owner:
            return
        self._deny(
            node,
            credentials,
            f"{credentials.name} não pode {action} {node.path}: só o dono ou um "
            "administrador",
            permission="dono",
        )

    def _file_info(self, file: File, *, with_content: bool) -> FileInfo:
        allocation = file_allocation(file, self._allocator)
        return FileInfo(
            path=file.path,
            inode=file.inode,
            size=file.logical_size,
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
            encrypted=file.encrypted,
            stored_size=file.size,
            acl=not file.acl.empty,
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


def _blocks_spanning(
    start: int, length: int, blocks: tuple[int, ...], device: BlockDevice
) -> set[int]:
    """Blocos de um arquivo que contêm o trecho ``[start, start+length)``."""
    size = device.block_size
    first, last = start // size, (start + length - 1) // size
    return {blocks[i] for i in range(first, min(last, len(blocks) - 1) + 1)}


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
            node.logical_size,
            (),
            node.owner,
            node.group,
            node.mode,
            encrypted=node.encrypted,
            acl=not node.acl.empty,
        )
    assert isinstance(node, Directory)
    wanted = Permission.READ | Permission.EXECUTE
    allowed = (
        root
        or decide(
            credentials, node.owner, node.group, node.mode, wanted, node.acl
        ).allowed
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
        acl=not node.acl.empty,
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
        acl=not directory.acl.empty,
    )
