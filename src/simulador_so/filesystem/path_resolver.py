"""Validação de nomes e resolução de caminhos.

Regras:

- caminhos absolutos começam em ``/``; os demais são relativos ao diretório
  de trabalho (CWD) da sessão;
- barras repetidas e a barra final são normalizadas (``/a//b/`` = ``/a/b``),
  mas uma barra final exige que o alvo seja um diretório;
- ``.`` é o próprio diretório e ``..`` é o diretório pai; ``..`` na raiz
  continua na raiz, como em POSIX — a navegação nunca ultrapassa ``/``;
- a resolução percorre os nós reais, componente a componente. Atravessar um
  arquivo como se fosse diretório (``/a/arquivo/x``, ``/a/arquivo/..``) é
  erro ``NotDirectory``.

Limites: nomes de até 255 bytes e caminhos de até 4096 bytes em UTF-8, sem
caractere nulo, sem caracteres de controle e sem espaços nas pontas do nome.
"""

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from simulador_so.domain.errors import (
    AlreadyExists,
    InvalidPath,
    NotDirectory,
    NotFound,
)
from simulador_so.filesystem.models import Directory, FileSystemNode

SEPARATOR = "/"
CURRENT = "."
PARENT = ".."
MAX_NAME_BYTES = 255
MAX_PATH_BYTES = 4096

TraverseCheck = Callable[[Directory], None]
"""Chamada para cada diretório em que a resolução procura um componente.

O sistema de arquivos usa esse gancho para exigir a permissão de travessia
(``x``); ela lança uma exceção se a travessia não for permitida."""


def validate_name(name: str) -> str:
    """Valida o nome de uma entrada de diretório e o devolve inalterado."""
    if not name:
        raise InvalidPath("nome vazio")
    if name in (CURRENT, PARENT):
        raise InvalidPath(f"{name!r} é reservado e não pode ser usado como nome")
    if SEPARATOR in name:
        raise InvalidPath(f"nome não pode conter '/': {name!r}")
    if any(unicodedata.category(char) == "Cc" for char in name):
        raise InvalidPath(f"nome contém caractere de controle: {name!r}")
    if name != name.strip():
        raise InvalidPath(f"nome não pode começar ou terminar com espaço: {name!r}")
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        raise InvalidPath(f"nome excede {MAX_NAME_BYTES} bytes: {name[:20]!r}...")
    return name


@dataclass(frozen=True, slots=True)
class ParsedPath:
    """Caminho decomposto, antes de ser resolvido contra a árvore."""

    text: str
    absolute: bool
    components: tuple[str, ...]
    trailing_slash: bool


def parse_path(path: str) -> ParsedPath:
    """Decompõe e valida a sintaxe de um caminho, sem consultar a árvore."""
    if not isinstance(path, str):
        raise InvalidPath(f"caminho deve ser texto (recebido: {path!r})")
    if not path:
        raise InvalidPath("caminho vazio")
    if "\0" in path:
        raise InvalidPath("caminho contém caractere nulo")
    if len(path.encode("utf-8")) > MAX_PATH_BYTES:
        raise InvalidPath(f"caminho excede {MAX_PATH_BYTES} bytes")
    components = tuple(part for part in path.split(SEPARATOR) if part)
    for component in components:
        if component not in (CURRENT, PARENT):
            validate_name(component)
    return ParsedPath(
        text=path,
        absolute=path.startswith(SEPARATOR),
        components=components,
        trailing_slash=path.endswith(SEPARATOR) and bool(components),
    )


@dataclass(frozen=True, slots=True)
class ParentLookup:
    """Resultado de resolver o diretório onde uma nova entrada será criada."""

    directory: Directory
    name: str
    trailing_slash: bool


class PathResolver:
    """Resolve caminhos textuais em nós da árvore."""

    def __init__(self, root: Directory) -> None:
        self._root = root

    @property
    def root(self) -> Directory:
        return self._root

    def resolve(
        self,
        path: str,
        cwd: Directory | None = None,
        traverse: TraverseCheck | None = None,
    ) -> FileSystemNode:
        """Devolve o nó apontado por ``path``; ele precisa existir."""
        parsed = parse_path(path)
        node = self._walk(
            self._start(parsed, cwd), parsed.components, parsed.text, traverse
        )
        if parsed.trailing_slash and not isinstance(node, Directory):
            raise NotDirectory(f"não é um diretório: {node.path}")
        return node

    def resolve_directory(
        self,
        path: str,
        cwd: Directory | None = None,
        traverse: TraverseCheck | None = None,
    ) -> Directory:
        node = self.resolve(path, cwd, traverse)
        if not isinstance(node, Directory):
            raise NotDirectory(f"não é um diretório: {node.path}")
        return node

    def resolve_parent(
        self,
        path: str,
        cwd: Directory | None = None,
        traverse: TraverseCheck | None = None,
    ) -> ParentLookup:
        """Resolve o diretório pai de uma entrada que será criada.

        O último componente é o nome da nova entrada e precisa ser um nome
        válido. Se o caminho não tiver nome final (``/``, ``.``, ``a/..``), o
        alvo já existe e a criação é rejeitada com ``AlreadyExists``.
        """
        parsed = parse_path(path)
        if not parsed.components or parsed.components[-1] in (CURRENT, PARENT):
            existing = self._walk(
                self._start(parsed, cwd), parsed.components, parsed.text, traverse
            )
            raise AlreadyExists(f"já existe: {existing.path}")
        parent = self._walk(
            self._start(parsed, cwd), parsed.components[:-1], parsed.text, traverse
        )
        if not isinstance(parent, Directory):
            raise NotDirectory(f"não é um diretório: {parent.path}")
        return ParentLookup(parent, parsed.components[-1], parsed.trailing_slash)

    def _start(self, parsed: ParsedPath, cwd: Directory | None) -> Directory:
        return self._root if parsed.absolute or cwd is None else cwd

    def _walk(
        self,
        start: Directory,
        components: tuple[str, ...],
        requested: str,
        traverse: TraverseCheck | None = None,
    ) -> FileSystemNode:
        node: FileSystemNode = start
        for component in components:
            if not isinstance(node, Directory):
                raise NotDirectory(f"não é um diretório: {node.path}")
            if traverse is not None:
                traverse(node)
            if component == CURRENT:
                continue
            if component == PARENT:
                node = node.parent if node.parent is not None else node
                continue
            child = node.child(component)
            if child is None:
                missing = _join(node.path, component)
                detail = "" if missing == requested else f" (ao resolver {requested!r})"
                raise NotFound(f"não encontrado: {missing}{detail}")
            node = child
        return node


def _join(directory_path: str, name: str) -> str:
    return f"/{name}" if directory_path == SEPARATOR else f"{directory_path}/{name}"
