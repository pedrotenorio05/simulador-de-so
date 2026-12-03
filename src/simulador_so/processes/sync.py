"""Mutex com dono e fila de espera FIFO (§8.5).

Modelo de execução: o escalonador opera sobre **threads** (tarefas), e é a
thread quem adquire e libera o mutex. Disputar um mutex ocupado bloqueia só
a thread que pediu; as outras do mesmo processo continuam.

Regras:

- ``lock`` num mutex livre: o processo passa a ser o **dono** e continua;
- ``lock`` num mutex ocupado: o processo vai para BLOQUEADO e entra no fim da
  fila de espera daquele mutex;
- ``unlock`` só pelo dono. Havendo fila, a posse passa **diretamente** ao
  primeiro da fila (*handoff*), que volta a PRONTO já como dono; assim
  ninguém "fura" a fila. Sem fila, o mutex fica livre.

Dois processos que travam mutexes em ordem inversa podem entrar em
**deadlock**. O simulador não o evita: a execução para e informa quem espera
por qual mutex.
"""

from collections import deque
from dataclasses import dataclass, field

from simulador_so.domain.errors import InvalidArgument, ProcessError

MAX_MUTEX_NAME = 32


def validate_mutex_name(name: str) -> None:
    if (
        not name
        or len(name) > MAX_MUTEX_NAME
        or not name.isprintable()
        or any(c.isspace() or c == ":" for c in name)
    ):
        raise InvalidArgument(
            f"nome de mutex inválido: {name!r} (1 a {MAX_MUTEX_NAME} caracteres, "
            "sem espaços nem ':')"
        )


@dataclass(slots=True)
class _Mutex:
    name: str
    owner: int | None = None
    waiters: deque[int] = field(default_factory=deque)
    acquisitions: int = 0
    contentions: int = 0


@dataclass(frozen=True, slots=True)
class MutexInfo:
    name: str
    owner: int | None
    waiters: tuple[int, ...]
    acquisitions: int
    contentions: int


class MutexTable:
    def __init__(self) -> None:
        self._mutexes: dict[str, _Mutex] = {}

    def info(self) -> tuple[MutexInfo, ...]:
        return tuple(
            MutexInfo(m.name, m.owner, tuple(m.waiters), m.acquisitions, m.contentions)
            for m in sorted(self._mutexes.values(), key=lambda m: m.name)
        )

    def owner(self, name: str) -> int | None:
        mutex = self._mutexes.get(name)
        return None if mutex is None else mutex.owner

    def lock(self, name: str, pid: int) -> bool:
        """``True`` se ``pid`` virou o dono; ``False`` se entrou na fila."""
        mutex = self._mutexes.setdefault(name, _Mutex(name))
        if mutex.owner == pid:
            raise ProcessError(f"P{pid} já é dono do mutex {name} (não é recursivo)")
        if mutex.owner is None:
            mutex.owner = pid
            mutex.acquisitions += 1
            return True
        mutex.contentions += 1
        mutex.waiters.append(pid)
        return False

    def unlock(self, name: str, pid: int) -> int | None:
        """Libera o mutex; devolve o PID que recebeu a posse, se houver."""
        mutex = self._mutexes.get(name)
        if mutex is None or mutex.owner != pid:
            owner = None if mutex is None else mutex.owner
            raise ProcessError(
                f"P{pid} não é dono do mutex {name} "
                f"(dono: {'ninguém' if owner is None else f'P{owner}'})"
            )
        if mutex.waiters:
            mutex.owner = mutex.waiters.popleft()
            mutex.acquisitions += 1
            return mutex.owner
        mutex.owner = None
        return None

    def check(self) -> None:
        """Invariantes: o dono nunca está na própria fila; ninguém espera duas vezes."""
        for mutex in self._mutexes.values():
            assert mutex.owner not in mutex.waiters, mutex
            assert len(set(mutex.waiters)) == len(mutex.waiters), mutex
            if mutex.owner is None:
                assert not mutex.waiters, f"fila sem dono em {mutex.name}"
