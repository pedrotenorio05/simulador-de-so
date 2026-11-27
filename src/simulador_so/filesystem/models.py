"""Nós da árvore do sistema de arquivos.

A árvore tem raiz ``/``; diretórios contêm entradas indexadas pelo nome e
arquivos são folhas. Estes modelos guardam estado e garantem invariantes
locais (nomes únicos por diretório, vínculo pai-filho consistente), mas **não**
decidem regras de operação: criar, remover e alterar nós é responsabilidade
de :class:`~simulador_so.filesystem.service.FileSystemService`. Os métodos
prefixados com ``_`` existem apenas para o serviço.

Cada nó tem um número de inode único e estável, usado como identificador
do proprietário quando os blocos de disco forem alocados.

Links simbólicos e físicos estão fora do escopo: cada nó tem exatamente um
pai e um caminho.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import ClassVar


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

    __slots__ = ("inode", "metadata", "name", "parent")

    kind: ClassVar[NodeKind]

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
    """Arquivo regular: folha da árvore com tamanho lógico e conteúdo opcional."""

    __slots__ = ("content", "size")

    kind = NodeKind.FILE

    def __init__(
        self,
        inode: int,
        name: str,
        parent: Directory,
        metadata: NodeMetadata,
        *,
        size: int,
        content: bytes | None,
    ) -> None:
        super().__init__(inode, name, parent, metadata)
        if content is not None and len(content) != size:
            raise ValueError("o tamanho lógico deve coincidir com o conteúdo")
        self.size = size
        self.content = content

    @property
    def content_mode(self) -> ContentMode:
        return ContentMode.SYNTHETIC if self.content is None else ContentMode.STORED
