"""Nós da árvore do sistema de arquivos.

A árvore tem raiz ``/``; diretórios contêm entradas indexadas pelo nome e
arquivos são folhas. Estes modelos guardam estado e garantem invariantes
locais (nomes únicos por diretório, vínculo pai-filho consistente), mas **não**
decidem regras de operação: criar, remover e alterar nós é responsabilidade
de :class:`~simulador_so.filesystem.service.FileSystemService`. Os métodos
prefixados com ``_`` existem apenas para o serviço.

Cada nó tem um número de inode único e estável, usado como identificador
do proprietário dos blocos de disco.

Links simbólicos e físicos estão fora do escopo: cada nó tem exatamente um
pai e um caminho.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import ClassVar

from simulador_so.filesystem.allocation import Extent
from simulador_so.security.permissions import (
    DEFAULT_DIRECTORY_MODE,
    DEFAULT_FILE_MODE,
    NO_ACL,
)


class NodeKind(Enum):
    DIRECTORY = "diretório"
    FILE = "arquivo"


class ContentMode(Enum):
    """Como o conteúdo de um arquivo é representado no simulador.

    ``STORED``: os bytes existem em memória (arquivos gravados com
    ``write_file``). ``SYNTHETIC``: só o tamanho lógico é conhecido (arquivos
    criados com ``create``, usados para demonstrar alocação sem conteúdo real).
    """

    STORED = "armazenado"
    SYNTHETIC = "sintético"


@dataclass(slots=True)
class NodeMetadata:
    """Instantes do relógio lógico, em ms."""

    created_at: int
    modified_at: int


class FileSystemNode:
    """Base comum de diretórios e arquivos."""

    __slots__ = ("acl", "group", "inode", "metadata", "mode", "name", "owner", "parent")

    kind: ClassVar[NodeKind]
    default_mode: ClassVar[int]

    def __init__(
        self,
        inode: int,
        name: str,
        parent: "Directory | None",
        metadata: NodeMetadata,
    ) -> None:
        self.inode = inode
        self.name = name
        self.parent = parent
        self.metadata = metadata
        # Dono, grupo e bits rwx (ver simulador_so.security.permissions).
        self.owner = 0
        self.group = 0
        self.mode = self.default_mode
        # Entradas extras de usuários e grupos nomeados (vazia = sem ACL).
        self.acl = NO_ACL

    @property
    def is_root(self) -> bool:
        return self.parent is None

    @property
    def path(self) -> str:
        """Caminho absoluto normalizado, ex.: ``/sistema/logs/app.log``."""
        names: list[str] = []
        node: FileSystemNode | None = self
        while node is not None and node.parent is not None:
            names.append(node.name)
            node = node.parent
        return "/" + "/".join(reversed(names))

    def ancestors(self) -> Iterator["Directory"]:
        """Diretórios acima deste nó, do pai até a raiz."""
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def is_ancestor_of(self, other: "FileSystemNode") -> bool:
        return any(ancestor is self for ancestor in other.ancestors())

    def __repr__(self) -> str:
        return f"{type(self).__name__}(inode={self.inode}, path={self.path!r})"


class Directory(FileSystemNode):
    """Diretório: coleção de entradas indexada pelo nome."""

    __slots__ = ("_children",)

    kind = NodeKind.DIRECTORY
    default_mode = DEFAULT_DIRECTORY_MODE

    def __init__(
        self,
        inode: int,
        name: str,
        parent: "Directory | None",
        metadata: NodeMetadata,
    ) -> None:
        super().__init__(inode, name, parent, metadata)
        self._children: dict[str, FileSystemNode] = {}

    @property
    def children(self) -> Mapping[str, FileSystemNode]:
        """Entradas do diretório, somente leitura."""
        return MappingProxyType(self._children)

    def child(self, name: str) -> FileSystemNode | None:
        return self._children.get(name)

    def is_empty(self) -> bool:
        return not self._children

    def _attach(self, node: FileSystemNode) -> None:
        if node.name in self._children:
            raise ValueError(f"entrada duplicada em {self.path!r}: {node.name!r}")
        if node.parent is not self:
            raise ValueError("o nó deve ter este diretório como pai")
        self._children[node.name] = node

    def _detach(self, name: str) -> FileSystemNode:
        return self._children.pop(name)


class File(FileSystemNode):
    """Arquivo regular: folha da árvore, equivalente a um inode.

    Guarda o tamanho, o modo do conteúdo e a referência de alocação
    (:class:`Extent`). Os bytes não ficam aqui: ficam nos blocos do disco
    simulado, que são a fonte única do conteúdo. Num arquivo cifrado, os
    blocos guardam o ciphertext, e ``size`` conta esses bytes.
    """

    __slots__ = ("cipher_overhead", "content_mode", "extent", "size")

    kind = NodeKind.FILE
    default_mode = DEFAULT_FILE_MODE

    def __init__(
        self,
        inode: int,
        name: str,
        parent: Directory,
        metadata: NodeMetadata,
        *,
        size: int,
        content_mode: ContentMode,
        extent: Extent | None = None,
    ) -> None:
        super().__init__(inode, name, parent, metadata)
        self.size = size
        self.content_mode = content_mode
        self.extent = extent if extent is not None else Extent()
        # Bytes de nonce e etiqueta somados ao conteúdo quando o arquivo é
        # cifrado; 0 indica arquivo em claro. ``size`` conta os bytes gravados.
        self.cipher_overhead = 0

    @property
    def encrypted(self) -> bool:
        return self.cipher_overhead > 0

    @property
    def logical_size(self) -> int:
        """Tamanho do conteúdo em claro (``size`` menos o overhead da cifra)."""
        return self.size - self.cipher_overhead
