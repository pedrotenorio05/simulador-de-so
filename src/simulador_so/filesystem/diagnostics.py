"""Diagnóstico estrutural do sistema de arquivos.

Verifica as invariantes da árvore sem alterá-la. É usado pelos testes de
propriedade (depois de cada operação, bem-sucedida ou não) e servirá de base
para o relatório detalhado de ocupação do disco.
"""

from simulador_so.filesystem.models import Directory, File, FileSystemNode


def find_tree_inconsistencies(root: Directory) -> list[str]:
    """Lista as violações de invariante encontradas; vazia se a árvore é íntegra.

    Invariantes verificadas:

    - a raiz não tem pai;
    - cada entrada está indexada pelo próprio nome e aponta para o diretório
      que a contém;
    - cada nó aparece uma única vez (sem ciclos nem compartilhamento) e tem
      inode único;
    - arquivos têm tamanho não negativo e, quando têm conteúdo, o tamanho
      lógico coincide com o número de bytes armazenados.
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
            if node.content is not None and len(node.content) != node.size:
                problems.append(
                    f"tamanho lógico ({node.size}) difere do conteúdo "
                    f"({len(node.content)} B): {location}"
                )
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
