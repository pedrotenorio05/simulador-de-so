"""Configuração do simulador.

A configuração é imutável e validada na criação: um simulador nunca é
montado a partir de parâmetros inconsistentes. Cada subsistema tem sua
própria seção de configuração.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum

from simulador_so.domain.errors import ConfigurationError, InvalidArgument
from simulador_so.domain.units import KIB, format_bytes
from simulador_so.domain.validation import (
    require_int,
    require_non_negative_int,
    require_positive_int,
)
from simulador_so.io.models import Direction, SchedulingAlgorithm

DEFAULT_SEED = 42

MIN_BLOCK_SIZE = 512
MAX_BLOCK_SIZE = 64 * KIB
MAX_TOTAL_BLOCKS = 1 << 20
MAX_TRACKS = 100_000


class AllocationMethod(Enum):
    """Estratégia de alocação de blocos do sistema de arquivos."""

    INDEXED = "indexada"
    CONTIGUOUS = "contígua"

    @classmethod
    def parse(cls, text: str) -> "AllocationMethod":
        """Aceita o nome com ou sem acento: ``indexada``, ``contigua``."""
        normalized = text.strip().lower().replace("í", "i")
        for method in cls:
            if method.value.replace("í", "i") == normalized:
                return method
        options = ", ".join(m.value.replace("í", "i") for m in cls)
        raise ConfigurationError(
            f"estratégia de alocação desconhecida: {text!r} (opções: {options})"
        )


@contextmanager
def _configuration_errors() -> Iterator[None]:
    """Converte falhas de validação de argumento em erro de configuração."""
    try:
        yield
    except InvalidArgument as error:
        raise ConfigurationError(error.message) from error


@dataclass(frozen=True, slots=True)
class FileSystemConfig:
    """Geometria do disco simulado usado pelo sistema de arquivos.

    - ``block_size``: bytes por bloco; potência de 2 entre 512 B e 64 KiB.
    - ``total_blocks``: quantidade de blocos do disco.
    - ``reserved_blocks``: blocos iniciais reservados a metadados do FS
      (superbloco, tabela de inodes e diretórios, representados de forma
      abstrata). Pelo menos 1.
    - ``allocation``: estratégia de alocação (indexada ou contígua).

    Sobram ao menos dois blocos alocáveis: o menor arquivo não vazio, na
    alocação indexada, ocupa um bloco de índice e um de dados.
    """

    block_size: int = 4 * KIB
    total_blocks: int = 1024
    reserved_blocks: int = 1
    allocation: AllocationMethod = AllocationMethod.INDEXED

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_int(self.block_size, "tamanho do bloco")
            require_int(self.total_blocks, "total de blocos")
            require_non_negative_int(self.reserved_blocks, "blocos reservados")
        if not isinstance(self.allocation, AllocationMethod):
            raise ConfigurationError(
                f"estratégia de alocação inválida: {self.allocation!r}"
            )
        size = self.block_size
        if not (MIN_BLOCK_SIZE <= size <= MAX_BLOCK_SIZE) or size & (size - 1):
            raise ConfigurationError(
                "tamanho do bloco deve ser potência de 2 entre "
                f"{format_bytes(MIN_BLOCK_SIZE)} e {format_bytes(MAX_BLOCK_SIZE)} "
                f"(recebido: {size} B)"
            )
        if self.reserved_blocks < 1:
            raise ConfigurationError("é preciso reservar ao menos 1 bloco de metadados")
        if not (self.reserved_blocks + 2 <= self.total_blocks <= MAX_TOTAL_BLOCKS):
            raise ConfigurationError(
                f"total de blocos deve estar entre {self.reserved_blocks + 2} "
                f"(reservados + 2) e {MAX_TOTAL_BLOCKS} (recebido: {self.total_blocks})"
            )

    @property
    def capacity_bytes(self) -> int:
        return self.block_size * self.total_blocks


@dataclass(frozen=True, slots=True)
class IOConfig:
    """Disco rígido simulado usado pela etapa de E/S.

    - ``tracks``: número de trilhas (0 a ``tracks - 1``); padrão 200, como nos
      exemplos clássicos de escalonamento.
    - ``initial_head`` e ``direction``: posição e sentido iniciais da cabeça.
    - ``algorithm``: escalonador usado quando nenhum é indicado.
    """

    tracks: int = 200
    initial_head: int = 0
    direction: Direction = Direction.UP
    algorithm: SchedulingAlgorithm = SchedulingAlgorithm.FCFS

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_positive_int(self.tracks, "número de trilhas")
            require_non_negative_int(self.initial_head, "posição inicial da cabeça")
        if self.tracks > MAX_TRACKS:
            raise ConfigurationError(f"número de trilhas acima de {MAX_TRACKS}")
        if self.initial_head >= self.tracks:
            raise ConfigurationError(
                f"cabeça na trilha {self.initial_head}, mas o disco tem "
                f"{self.tracks} trilhas (0 a {self.tracks - 1})"
            )
        if not isinstance(self.direction, Direction):
            raise ConfigurationError(f"sentido inválido: {self.direction!r}")
        if not isinstance(self.algorithm, SchedulingAlgorithm):
            raise ConfigurationError(f"algoritmo inválido: {self.algorithm!r}")


@dataclass(frozen=True, slots=True)
class SimulatorConfig:
    """Parâmetros globais da simulação.

    ``seed`` alimenta o único gerador pseudoaleatório do simulador: a mesma
    semente, com a mesma configuração e os mesmos comandos, produz sempre o
    mesmo resultado.
    """

    seed: int = DEFAULT_SEED
    filesystem: FileSystemConfig = field(default_factory=FileSystemConfig)
    io: IOConfig = field(default_factory=IOConfig)

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_non_negative_int(self.seed, "seed")
        if not isinstance(self.filesystem, FileSystemConfig):
            raise ConfigurationError("configuração do sistema de arquivos inválida")
        if not isinstance(self.io, IOConfig):
            raise ConfigurationError("configuração de E/S inválida")
