"""Resolução de caminhos sobre uma árvore montada diretamente pelos modelos.

Árvore usada::

    /
    ├── a/
    │   ├── b/
    │   ├── d/
    │   └── arquivo.txt
    └── c/
"""

import pytest

from simulador_so.domain.errors import (
    AlreadyExists,
    InvalidPath,
    NotDirectory,
    NotFound,
)
from simulador_so.filesystem.models import ContentMode, Directory, File, NodeMetadata
from simulador_so.filesystem.path_resolver import (
    MAX_NAME_BYTES,
    MAX_PATH_BYTES,
    PathResolver,
    parse_path,
    validate_name,
)


class Tree:
    def __init__(self) -> None:
        self._next_inode = 1
        self.root = Directory(self._inode(), "", None, NodeMetadata(0, 0))
        self.a = self.mkdir(self.root, "a")
        self.b = self.mkdir(self.a, "b")
        self.d = self.mkdir(self.a, "d")
        self.c = self.mkdir(self.root, "c")
        self.file = File(
            self._inode(),
            "arquivo.txt",
            self.a,
            NodeMetadata(0, 0),
            size=3,
            content_mode=ContentMode.SYNTHETIC,
        )
        self.a._attach(self.file)
        self.resolver = PathResolver(self.root)

    def _inode(self) -> int:
        inode = self._next_inode
        self._next_inode += 1
        return inode

    def mkdir(self, parent: Directory, name: str) -> Directory:
        directory = Directory(self._inode(), name, parent, NodeMetadata(0, 0))
        parent._attach(directory)
        return directory


@pytest.fixture
def tree() -> Tree:
    return Tree()


# --- Testes de aceitação da etapa 1, item 2 --------------------------------


def test_resolves_absolute_path(tree: Tree) -> None:
    assert tree.resolver.resolve("/a/b") is tree.b


def test_resolves_relative_path_from_cwd(tree: Tree) -> None:
    assert tree.resolver.resolve("a/b", cwd=tree.root) is tree.b
    assert tree.resolver.resolve("b", cwd=tree.a) is tree.b


def test_resolves_parent_reference(tree: Tree) -> None:
    assert tree.resolver.resolve("../b", cwd=tree.d) is tree.b


def test_resolves_current_directory(tree: Tree) -> None:
    assert tree.resolver.resolve(".", cwd=tree.d) is tree.d


def test_resolves_root(tree: Tree) -> None:
    assert tree.resolver.resolve("/", cwd=tree.d) is tree.root


# --- Normalização ----------------------------------------------------------


@pytest.mark.parametrize(
    "path", ["/a//b", "//a/b", "/a/b/", "/a/./b", "/a/d/../b", "/./a/b/.", "/c/../a/b"]
)
def test_normalizes_equivalent_spellings(tree: Tree, path: str) -> None:
    assert tree.resolver.resolve(path) is tree.b


@pytest.mark.parametrize("path", ["/..", "/../..", "/../a/..", "../../.."])
def test_parent_of_root_is_root(tree: Tree, path: str) -> None:
    assert tree.resolver.resolve(path, cwd=tree.root) is tree.root


def test_dotdot_never_escapes_root(tree: Tree) -> None:
    assert tree.resolver.resolve("../../../a/b", cwd=tree.d) is tree.b


def test_absolute_path_ignores_cwd(tree: Tree) -> None:
    assert tree.resolver.resolve("/c", cwd=tree.d) is tree.c


def test_relative_path_without_cwd_starts_at_root(tree: Tree) -> None:
    assert tree.resolver.resolve("a/b") is tree.b


def test_node_paths_are_normalized(tree: Tree) -> None:
    assert tree.root.path == "/"
    assert tree.b.path == "/a/b"
    assert tree.file.path == "/a/arquivo.txt"


# --- Erros -----------------------------------------------------------------


def test_missing_component_reports_the_missing_path(tree: Tree) -> None:
    with pytest.raises(
        NotFound, match=r"não encontrado: /a/x \(ao resolver '/a/x/y'\)"
    ):
        tree.resolver.resolve("/a/x/y")


def test_missing_final_component(tree: Tree) -> None:
    with pytest.raises(NotFound, match=r"^não encontrado: /zzz$"):
        tree.resolver.resolve("/zzz")


@pytest.mark.parametrize(
    "path", ["/a/arquivo.txt/x", "/a/arquivo.txt/..", "/a/arquivo.txt/."]
)
def test_traversing_a_file_is_not_directory(tree: Tree, path: str) -> None:
    with pytest.raises(NotDirectory, match=r"/a/arquivo\.txt"):
        tree.resolver.resolve(path)


def test_trailing_slash_on_file_is_not_directory(tree: Tree) -> None:
    with pytest.raises(NotDirectory):
        tree.resolver.resolve("/a/arquivo.txt/")


def test_resolve_directory_rejects_files(tree: Tree) -> None:
    with pytest.raises(NotDirectory):
        tree.resolver.resolve_directory("/a/arquivo.txt")
    assert tree.resolver.resolve_directory("/a") is tree.a


@pytest.mark.parametrize("path", ["", "/a/\0b"])
def test_rejects_empty_or_nul_paths(tree: Tree, path: str) -> None:
    with pytest.raises(InvalidPath):
        tree.resolver.resolve(path)


def test_rejects_too_long_path() -> None:
    with pytest.raises(InvalidPath, match="caminho excede"):
        parse_path("/" + "a/" * (MAX_PATH_BYTES // 2 + 1))


# --- resolve_parent --------------------------------------------------------


def test_resolve_parent_returns_directory_and_new_name(tree: Tree) -> None:
    lookup = tree.resolver.resolve_parent("/a/b/novo")
    assert (lookup.directory, lookup.name, lookup.trailing_slash) == (
        tree.b,
        "novo",
        False,
    )


def test_resolve_parent_relative_to_cwd(tree: Tree) -> None:
    lookup = tree.resolver.resolve_parent("../b/novo", cwd=tree.d)
    assert lookup.directory is tree.b
    assert lookup.name == "novo"


def test_resolve_parent_keeps_trailing_slash_flag(tree: Tree) -> None:
    lookup = tree.resolver.resolve_parent("/c/novo/")
    assert lookup.directory is tree.c
    assert lookup.name == "novo"
    assert lookup.trailing_slash is True


@pytest.mark.parametrize("path", ["/", ".", "..", "/a/..", "/a/b/."])
def test_resolve_parent_without_final_name_means_target_exists(
    tree: Tree, path: str
) -> None:
    with pytest.raises(AlreadyExists, match="já existe"):
        tree.resolver.resolve_parent(path, cwd=tree.a)


def test_resolve_parent_requires_existing_parent(tree: Tree) -> None:
    with pytest.raises(NotFound, match="/inexistente"):
        tree.resolver.resolve_parent("/inexistente/novo")


def test_resolve_parent_rejects_file_as_parent(tree: Tree) -> None:
    with pytest.raises(NotDirectory):
        tree.resolver.resolve_parent("/a/arquivo.txt/novo")


# --- Nomes -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["app.log", "relatório final", "a-b_c.1", "ç" * 127])
def test_valid_names(name: str) -> None:
    assert validate_name(name) == name


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "a/b",
        "tab\there",
        "quebra\nlinha",
        " espaco",
        "espaco ",
        "x" * 256,
    ],
)
def test_invalid_names(name: str) -> None:
    with pytest.raises(InvalidPath):
        validate_name(name)


def test_name_limit_is_measured_in_utf8_bytes() -> None:
    validate_name("a" * MAX_NAME_BYTES)
    with pytest.raises(InvalidPath):
        validate_name("ç" * 128)  # 256 bytes em UTF-8


def test_invalid_component_inside_path_is_rejected(tree: Tree) -> None:
    with pytest.raises(InvalidPath):
        tree.resolver.resolve("/a/ b")
