"""Utilitários de teste do sistema de arquivos."""

from simulador_so.filesystem.models import Directory, File, FileSystemNode
from simulador_so.filesystem.service import FileSystemService

Snapshot = tuple[tuple[object, ...], ...]


def snapshot(fs: FileSystemService) -> Snapshot:
    """Estado observável completo da árvore **e do disco**.

    Usado para provar que uma operação que falha não altera nada: nem nós,
    nem metadados, nem o estado, o dono ou o conteúdo de qualquer bloco.
    """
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
                    (node.owner, node.group, node.mode, node.acl),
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
                    node.content_mode,
                    node.extent,
                    node.metadata.created_at,
                    node.metadata.modified_at,
                    (node.owner, node.group, node.mode, node.acl),
                )
            )

    visit(fs.root)
    for block in fs.device.blocks():
        rows.append(
            (
                "block",
                block.index,
                block.kind,
                block.owner,
                block.used_bytes,
                block.data,
                block.checksum,
            )
        )
    return tuple(rows)


def paths(fs: FileSystemService) -> list[str]:
    return [str(row[0]) for row in snapshot(fs) if row[0] != "block"]
