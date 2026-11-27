"""Tipos da etapa de E/S: requisições, movimentos da cabeça e resultados.

Unidades: posições e deslocamentos da cabeça do HDD são medidos em
**trilhas**; instantes de chegada, em ms do relógio lógico.
"""

from dataclasses import dataclass
from enum import Enum

from simulador_so.domain.errors import InvalidArgument


class Operation(Enum):
    READ = "leitura"
    WRITE = "gravação"


class Direction(Enum):
    """Sentido do movimento da cabeça."""

    UP = "crescente"  # rumo às trilhas de número maior
    DOWN = "decrescente"  # rumo à trilha 0

    @property
    def opposite(self) -> "Direction":
        return Direction.DOWN if self is Direction.UP else Direction.UP

    @classmethod
    def parse(cls, text: str) -> "Direction":
        aliases = {"up": cls.UP, "crescente": cls.UP, "down": cls.DOWN}
        aliases["decrescente"] = cls.DOWN
        try:
            return aliases[text.strip().lower()]
        except KeyError:
            raise InvalidArgument(
                f"sentido desconhecido: {text!r} (opções: up, down)"
            ) from None


class SchedulingAlgorithm(Enum):
    FCFS = "FCFS"
    SSTF = "SSTF"
    SCAN = "SCAN"
    CSCAN = "C-SCAN"

    @classmethod
    def parse(cls, text: str) -> "SchedulingAlgorithm":
        normalized = text.strip().upper().replace("-", "").replace("_", "")
        for algorithm in cls:
            if algorithm.value.replace("-", "") == normalized:
                return algorithm
        options = ", ".join(a.value.lower().replace("-", "") for a in cls)
        raise InvalidArgument(
            f"algoritmo de escalonamento desconhecido: {text!r} (opções: {options})"
        )


class MoveKind(Enum):
    SERVICE = "atendimento"  # a cabeça vai até uma requisição e a atende
    LIMIT = "até o limite"  # SCAN/C-SCAN: vai até a borda do disco
    RETURN = "retorno"  # C-SCAN: volta da borda até a outra borda


@dataclass(frozen=True, slots=True)
class DiskRequest:
    """Pedido de acesso a uma trilha do disco.

    ``block`` é o bloco lógico do FS que originou o pedido, quando houver;
    ``origin`` descreve quem pediu (ex.: ``fs:/a/b leitura`` ou ``manual``).
    """

    id: int
    operation: Operation
    track: int
    size: int
    origin: str
    arrival_time: int
    block: int | None = None


@dataclass(frozen=True, slots=True)
class Movement:
    start: int
    end: int
    kind: MoveKind
    request: DiskRequest | None = None

    @property
    def distance(self) -> int:
        return abs(self.end - self.start)


@dataclass(frozen=True, slots=True)
class ScheduleResult:
    """Atendimento de um lote de requisições por um algoritmo."""

    algorithm: SchedulingAlgorithm
    start_head: int
    start_direction: Direction
    final_head: int
    final_direction: Direction
    served: tuple[DiskRequest, ...]
    movements: tuple[Movement, ...]

    @property
    def total_distance(self) -> int:
        return sum(movement.distance for movement in self.movements)

    @property
    def return_distance(self) -> int:
        """Parte do total gasta no retorno do C-SCAN (borda a borda)."""
        return sum(m.distance for m in self.movements if m.kind is MoveKind.RETURN)

    @property
    def limit_distance(self) -> int:
        """Parte do total gasta indo até a borda do disco (SCAN/C-SCAN)."""
        return sum(m.distance for m in self.movements if m.kind is MoveKind.LIMIT)

    @property
    def path(self) -> tuple[int, ...]:
        """Trilhas visitadas, a partir da posição inicial da cabeça."""
        return (self.start_head, *(m.end for m in self.movements))

    @property
    def average_distance(self) -> float:
        return self.total_distance / len(self.served) if self.served else 0.0
