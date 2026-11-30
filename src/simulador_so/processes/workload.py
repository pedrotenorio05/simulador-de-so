"""Carga de trabalho aleatória, reproduzível pela semente (§8.7, item 9).

Os valores saem de um ``random.Random`` semeado (o do simulador, controlado
por ``--seed``, ou um próprio): a mesma semente gera os mesmos processos e,
como o escalonamento é determinístico, a mesma linha do tempo. A carga não
usa mutexes, para não criar deadlocks por acaso.
"""

import random
from dataclasses import dataclass

from simulador_so.config import MAX_PRIORITY_LEVEL, MIN_PRIORITY_LEVEL
from simulador_so.io.models import Operation
from simulador_so.processes.models import PageReference, Syscall

MAX_RANDOM_PROCESSES = 50


@dataclass(frozen=True, slots=True)
class ProcessSpec:
    name: str
    burst: int
    priority: int
    arrival: int
    memory: int
    refs: tuple[PageReference, ...]
    syscalls: tuple[Syscall, ...]


def random_workload(
    rng: random.Random, count: int, *, page_size: int, tracks: int
) -> list[ProcessSpec]:
    if not 1 <= count <= MAX_RANDOM_PROCESSES:
        raise ValueError(f"quantidade fora de 1 a {MAX_RANDOM_PROCESSES}")
    specs = []
    for index in range(count):
        burst = rng.randint(2, 8)
        pages = rng.randint(1, 4)
        refs = tuple(
            PageReference(rng.randrange(pages), rng.random() < 0.3)
            for _ in range(rng.randint(2, 5))
        )
        syscalls: tuple[Syscall, ...] = ()
        if rng.random() < 0.5:
            operation = Operation.READ if rng.random() < 0.6 else Operation.WRITE
            syscalls = (
                Syscall(
                    rng.randint(1, burst - 1), operation, track=rng.randrange(tracks)
                ),
            )
        specs.append(
            ProcessSpec(
                name=f"aleat{index + 1}",
                burst=burst,
                priority=rng.randint(MIN_PRIORITY_LEVEL, MAX_PRIORITY_LEVEL),
                arrival=rng.randint(0, 10),
                memory=pages * page_size - rng.randrange(page_size // 2),
                refs=refs,
                syscalls=syscalls,
            )
        )
    return specs
