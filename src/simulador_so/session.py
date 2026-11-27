"""Sessão do usuário: estado de interação que não pertence ao sistema simulado.

A sessão guarda o diretório de trabalho (CWD), a partir do qual caminhos
relativos são resolvidos. O usuário autenticado fica no controle de acesso
(:mod:`simulador_so.security.access`). Mudar de diretório exige permissão de
travessia (``x``) no destino.

O CWD é uma referência ao próprio nó do diretório, não um texto. Para que
essa referência nunca aponte para um diretório removido, o FS impede remover
o CWD ou um ancestral dele.
"""

from simulador_so.filesystem.models import Directory
from simulador_so.filesystem.service import DirectoryInfo, FileSystemService


class Session:
    def __init__(self, filesystem: FileSystemService) -> None:
        self._filesystem = filesystem
        self._cwd = filesystem.root

    @property
    def cwd(self) -> Directory:
        return self._cwd

    @property
    def cwd_path(self) -> str:
        return self._cwd.path

    def reset(self) -> None:
        """Volta o CWD para a raiz atual (após formatar o FS ou trocar de usuário)."""
        self._cwd = self._filesystem.root

    def move_to(self, directory: Directory) -> None:
        """Coloca a sessão num diretório já autorizado (ex.: o pessoal, no login)."""
        self._cwd = directory

    def change_directory(self, path: str) -> DirectoryInfo:
        """Muda o CWD; o alvo precisa existir e ser um diretório."""
        target = self._filesystem.enter_directory(path, self._cwd)
        self._cwd = target
        info = self._filesystem.stat(target.path)
        assert isinstance(info, DirectoryInfo)
        return info
