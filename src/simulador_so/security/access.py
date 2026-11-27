"""Credenciais em vigor: o usuário da sessão ou o modo núcleo.

O sistema de arquivos consulta :meth:`AccessControl.current` em cada
operação. Assim a autorização acontece dentro do FS, e nenhuma interface
precisa (nem consegue) passar credenciais por conta própria.

O **modo núcleo** é uma capacidade interna do simulador, usada por serviços
como o antivírus para ler blocos brutos. Não existe comando nem parâmetro
que um usuário possa usar para ativá-lo; cada elevação é registrada na
auditoria por quem a solicita.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from simulador_so.security.permissions import KERNEL, Credentials


class AccessControl:
    def __init__(self) -> None:
        self._user: Credentials | None = None
        self._kernel_depth = 0

    def current(self) -> Credentials | None:
        """Credenciais efetivas; ``None`` se ninguém estiver autenticado."""
        return KERNEL if self._kernel_depth else self._user

    @property
    def user(self) -> Credentials | None:
        """O usuário da sessão, ignorando uma elevação ao modo núcleo."""
        return self._user

    def set_user(self, credentials: Credentials | None) -> None:
        if credentials is not None and credentials.kernel:
            raise ValueError("o modo núcleo não pode ser o usuário da sessão")
        self._user = credentials

    @contextmanager
    def kernel(self) -> Iterator[None]:
        self._kernel_depth += 1
        try:
            yield
        finally:
            self._kernel_depth -= 1
