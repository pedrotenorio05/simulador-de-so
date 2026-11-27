"""Utilitários de teste do sistema de arquivos."""

from simulador_so.filesystem.models import Directory, File, FileSystemNode
from simulador_so.filesystem.service import FileSystemService

Snapshot = tuple[tuple[object, ...], ...]


def snapshot(fs: FileSystemService) -> Snapshot:
    """Estado observável completo da árvore, para comparar antes e depois."""
    rows: list[tuple[object, ...]] = []

    def visit(node: FileSystemNode) -> None:
        if isinstance(node, Directory):
            rows.append(
                (
                    node.path,
                    "dir",
                    node.inode,
                    node.metadata.created_at,
                    node.metadata.modified_at,
                )
            )
            for name in sorted(node.children):
                visit(node.children[name])
        else:
            assert isinstance(node, File)
            rows.append(
                (
                    node.path,
                    "file",
                    node.inode,
                    node.size,
                    node.content,
                    node.metadata.created_at,
                    node.metadata.modified_at,
                )
            )

    visit(fs.root)
    return tuple(rows)


def paths(fs: FileSystemService) -> list[str]:
    return [str(row[0]) for row in snapshot(fs)]
