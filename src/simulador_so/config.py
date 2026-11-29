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
from simulador_so.domain.units import KIB, MIB, format_bytes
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
    - ``algorithm``: escalonador usado quando nenhum é indicado;
    - ``tracks_per_ms`` e ``transfer_ms``: modelo de tempo usado quando os
      processos esperam pela E/S (etapa 5). Atender uma requisição leva
      ``⌈deslocamento / tracks_per_ms⌉ + transfer_ms`` ms.
    """

    tracks: int = 200
    initial_head: int = 0
    direction: Direction = Direction.UP
    algorithm: SchedulingAlgorithm = SchedulingAlgorithm.FCFS
    tracks_per_ms: int = 20
    transfer_ms: int = 1

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_positive_int(self.tracks, "número de trilhas")
            require_non_negative_int(self.initial_head, "posição inicial da cabeça")
            require_positive_int(self.tracks_per_ms, "trilhas por ms")
            require_non_negative_int(self.transfer_ms, "tempo de transferência")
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


MIN_PBKDF2_ITERATIONS = 1_000


@dataclass(frozen=True, slots=True)
class SecurityConfig:
    """Parâmetros de autenticação.

    - ``pbkdf2_iterations``: iterações do PBKDF2-HMAC-SHA256 (padrão 600 mil,
      a recomendação da OWASP). Valores baixos só servem para testes rápidos.
    - ``max_failed_logins``: falhas seguidas que bloqueiam a conta até um
      administrador desbloqueá-la.
    - ``min_password_length``: tamanho mínimo da senha, em caracteres.
    """

    pbkdf2_iterations: int = 600_000
    max_failed_logins: int = 3
    min_password_length: int = 8

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_positive_int(self.pbkdf2_iterations, "iterações do PBKDF2")
            require_positive_int(self.max_failed_logins, "tentativas de login")
            require_positive_int(self.min_password_length, "tamanho mínimo da senha")
        if self.pbkdf2_iterations < MIN_PBKDF2_ITERATIONS:
            raise ConfigurationError(
                f"o PBKDF2 precisa de ao menos {MIN_PBKDF2_ITERATIONS} iterações"
            )


class FitStrategy(Enum):
    """Escolha do intervalo livre na região reservada contígua."""

    FIRST_FIT = "first-fit"
    BEST_FIT = "best-fit"

    @classmethod
    def parse(cls, text: str) -> "FitStrategy":
        normalized = text.strip().lower().replace("_", "-")
        for strategy in cls:
            if strategy.value == normalized:
                return strategy
        options = ", ".join(s.value for s in cls)
        raise InvalidArgument(f"estratégia desconhecida: {text!r} (opções: {options})")


MIN_PAGE_SIZE = 256
DEFAULT_SWAP_SLOTS = 64
MAX_RAM_SIZE = 64 * MIB


@dataclass(frozen=True, slots=True)
class MemoryConfig:
    """Layout da RAM simulada no modelo híbrido (§7.1).

    A RAM tem duas regiões que não se sobrepõem:

    - **reservada**, contígua, em ``[reserved_start, reserved_start +
      reserved_size)``. O núcleo ocupa os primeiros ``kernel_size`` bytes
      dela, fixo; o resto atende processos críticos;
    - **dinâmica**, com ``frame_count`` molduras de ``page_size`` bytes a
      partir de ``frames_start`` (alinhado à página).

    O padrão é uma RAM pequena (32 KiB) de propósito: com só quatro
    molduras, a substituição de páginas aparece já nos primeiros exemplos.
    """

    ram_size: int = 32 * KIB
    reserved_start: int = 0
    reserved_size: int = 16 * KIB
    kernel_size: int = 4 * KIB
    page_size: int = 4 * KIB
    frames_start: int = 16 * KIB
    frame_count: int = 4
    swap_slots: int = DEFAULT_SWAP_SLOTS
    fit: FitStrategy = FitStrategy.FIRST_FIT

    def __post_init__(self) -> None:
        with _configuration_errors():
            for value, name in (
                (self.ram_size, "tamanho da RAM"),
                (self.reserved_size, "tamanho da região reservada"),
                (self.page_size, "tamanho de página"),
                (self.frame_count, "número de molduras"),
            ):
                require_positive_int(value, name)
            for value, name in (
                (self.reserved_start, "início da região reservada"),
                (self.kernel_size, "tamanho do núcleo"),
                (self.frames_start, "início das molduras"),
                (self.swap_slots, "número de slots de swap"),
            ):
                require_non_negative_int(value, name)
        if self.ram_size > MAX_RAM_SIZE:
            raise ConfigurationError(f"RAM acima de {MAX_RAM_SIZE // MIB} MiB")
        page = self.page_size
        if page < MIN_PAGE_SIZE or page & (page - 1):
            raise ConfigurationError(
                "tamanho de página deve ser potência de 2, a partir de "
                f"{MIN_PAGE_SIZE} B"
            )
        if self.frames_start % page:
            raise ConfigurationError(
                "o início das molduras precisa estar alinhado ao tamanho de página"
            )
        reserved_end = self.reserved_start + self.reserved_size
        frames_end = self.frames_start + self.frame_count * page
        if reserved_end > self.ram_size:
            raise ConfigurationError("a região reservada ultrapassa o fim da RAM")
        if frames_end > self.ram_size:
            raise ConfigurationError("as molduras ultrapassam o fim da RAM")
        if self.reserved_start < frames_end and self.frames_start < reserved_end:
            raise ConfigurationError(
                "a região reservada e as molduras dinâmicas se sobrepõem"
            )
        if self.kernel_size > self.reserved_size:
            raise ConfigurationError("o núcleo não cabe na região reservada")
        if not isinstance(self.fit, FitStrategy):
            raise ConfigurationError(f"estratégia de alocação inválida: {self.fit!r}")

    @property
    def reserved_end(self) -> int:
        return self.reserved_start + self.reserved_size

    @property
    def frames_end(self) -> int:
        return self.frames_start + self.frame_count * self.page_size

    @property
    def first_frame(self) -> int:
        """Número da primeira moldura dinâmica (molduras são numeradas pela
        posição física: moldura ``n`` começa no endereço ``n × página``)."""
        return self.frames_start // self.page_size


def paged_memory(
    page_size: int, frame_count: int, swap_slots: int = DEFAULT_SWAP_SLOTS
) -> MemoryConfig:
    """Layout padrão com outra geometria de páginas.

    Mantém a região reservada padrão e põe as molduras logo depois dela,
    alinhadas à página; a RAM termina na última moldura.
    """
    base = MemoryConfig()
    frames_start = -(-base.reserved_end // page_size) * page_size
    return MemoryConfig(
        ram_size=frames_start + frame_count * page_size,
        page_size=page_size,
        frames_start=frames_start,
        frame_count=frame_count,
        swap_slots=swap_slots,
    )


MIN_PRIORITY_LEVEL = 1
MAX_PRIORITY_LEVEL = 5
MAX_QUANTUM = 1000


@dataclass(frozen=True, slots=True)
class ProcessConfig:
    """Escalonamento de processos (etapa 5).

    - ``quantum``: fatia de tempo do Round-Robin, em ms lógicos (1 tick = 1 ms);
    - ``preemption``: se a chegada (ou o desbloqueio) de um processo de
      prioridade **mais alta** interrompe o que está executando;
    - prioridades vão de 1 (mais alta) a 5 (mais baixa).
    """

    quantum: int = 3
    preemption: bool = True

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_positive_int(self.quantum, "quantum")
        if self.quantum > MAX_QUANTUM:
            raise ConfigurationError(f"quantum acima de {MAX_QUANTUM} ms")
        if not isinstance(self.preemption, bool):
            raise ConfigurationError("preempção deve ser verdadeiro ou falso")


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
    security: SecurityConfig = field(default_factory=SecurityConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    process: ProcessConfig = field(default_factory=ProcessConfig)

    def __post_init__(self) -> None:
        with _configuration_errors():
            require_non_negative_int(self.seed, "seed")
        if not isinstance(self.filesystem, FileSystemConfig):
            raise ConfigurationError("configuração do sistema de arquivos inválida")
        if not isinstance(self.io, IOConfig):
            raise ConfigurationError("configuração de E/S inválida")
        if not isinstance(self.security, SecurityConfig):
            raise ConfigurationError("configuração de segurança inválida")
        if not isinstance(self.memory, MemoryConfig):
            raise ConfigurationError("configuração de memória inválida")
        if not isinstance(self.process, ProcessConfig):
            raise ConfigurationError("configuração de processos inválida")
