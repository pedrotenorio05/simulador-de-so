"""Estratégias de alocação de blocos.

O serviço do FS conversa apenas com :class:`AllocationStrategy`. Cada arquivo
guarda no inode um :class:`Extent` com um único número de bloco, a *âncora*,
cujo significado depende da estratégia: o bloco de índice (indexada), o
primeiro bloco (contígua) ou o início da cadeia (encadeada). Junto com o
tamanho lógico do arquivo, ela basta para localizar todos os blocos.

Isso permite acrescentar estratégias sem alterar a API do FS.

Fórmulas usadas em todas as estratégias:

- ``blocos_de_dados = ceil(tamanho_logico / tamanho_bloco)``;
- ``fragmentacao_interna = blocos_de_dados * tamanho_bloco - tamanho_logico``.

Blocos de controle (como o bloco de índice) são **overhead de metadados** e
não entram na capacidade de dados do arquivo.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar

from simulador_so.domain.errors import FileTooLarge, NoSpace
from simulador_so.domain.units import ceil_div, format_bytes
from simulador_so.domain.validation import require_non_negative_int
from simulador_so.filesystem.block_device import BlockDevice, BlockKind

POINTER_SIZE = 4
"""Bytes de cada ponteiro de bloco gravado no bloco de índice."""


@dataclass(frozen=True, slots=True)
class Extent:
    """Referência de alocação guardada no inode de um arquivo.

    ``anchor`` é um único número de bloco cujo significado depende da
    estratégia (bloco de índice, primeiro bloco ou início da cadeia);
    ``None`` significa que o arquivo não ocupa blocos.
    """

    anchor: int | None = None


@dataclass(frozen=True, slots=True)
class BlockRequirement:
    """Blocos que um arquivo de certo tamanho ocupa numa estratégia."""

    data_blocks: int
    overhead_blocks: int

    @property
    def total(self) -> int:
        return self.data_blocks + self.overhead_blocks


@dataclass(frozen=True, slots=True)
class ExternalFragmentation:
    """Avaliação de fragmentação externa segundo a estratégia em uso."""

    applicable: bool
    explanation: str


@dataclass(frozen=True, slots=True)
class CompactionAdvice:
    needed: bool
    reason: str


def block_layout(size: int, block_size: int) -> list[int]:
    """Bytes válidos em cada bloco de dados de um arquivo de ``size`` bytes.

    Todos os blocos ficam cheios, exceto possivelmente o último:
    ``block_layout(10240, 4096) == [4096, 4096, 2048]``.
    """
    count = ceil_div(size, block_size)
    if count == 0:
        return []
    return [block_size] * (count - 1) + [size - (count - 1) * block_size]


class AllocationStrategy(ABC):
    """Contrato entre o serviço do FS e uma política de alocação."""

    name: ClassVar[str]

    def __init__(self, device: BlockDevice) -> None:
        self._device = device

    @property
    def device(self) -> BlockDevice:
        return self._device

    @abstractmethod
    def requirement(self, size: int) -> BlockRequirement:
        """Blocos necessários para um arquivo de ``size`` bytes."""

    @property
    @abstractmethod
    def max_file_size(self) -> int:
        """Maior tamanho lógico que a estratégia consegue endereçar."""

    @abstractmethod
    def resize(self, owner: int, extent: Extent, size: int, new_size: int) -> Extent:
        """Ajusta a alocação de um arquivo de ``size`` para ``new_size`` bytes.

        Valida tudo antes de alterar qualquer bloco: se faltar espaço ou o
        tamanho exceder o máximo, lança o erro e o disco fica intacto.
        Alocar um arquivo novo é redimensioná-lo a partir de ``Extent()``.
        """

    @abstractmethod
    def release(self, owner: int, extent: Extent, size: int) -> None:
        """Libera todos os blocos do arquivo."""

    @abstractmethod
    def data_blocks(self, extent: Extent, size: int) -> tuple[int, ...]:
        """Blocos de dados do arquivo, na ordem do conteúdo."""

    @abstractmethod
    def overhead_blocks(self, extent: Extent, size: int) -> tuple[int, ...]:
        """Blocos de controle do arquivo (ex.: bloco de índice)."""

    @abstractmethod
    def largest_new_file(self) -> int:
        """Maior arquivo novo que caberia agora, em bytes."""

    @abstractmethod
    def external_fragmentation(self) -> ExternalFragmentation: ...

    @abstractmethod
    def compaction_advice(self) -> CompactionAdvice: ...

    def _ensure_free(self, needed: int, new_size: int, detail: str) -> None:
        free = self._device.free_count()
        if needed > free:
            raise NoSpace(
                f"espaço insuficiente para {format_bytes(new_size, exact=True)}: "
                f"são necessários {needed} blocos livres ({detail}), há {free}"
            )


class IndexedAllocation(AllocationStrategy):
    """Alocação indexada de nível único.

    Cada arquivo não vazio tem um bloco de índice com um ponteiro de 4 bytes
    para cada bloco de dados, na ordem do conteúdo. Os blocos de dados podem
    estar em qualquer posição do disco; por isso blocos livres dispersos
    continuam utilizáveis e não há fragmentação externa.

    Política de escolha: sempre os blocos livres de menor índice (primeiro o
    bloco de índice, depois os de dados). Ao crescer, o arquivo mantém seus
    blocos e recebe novos; ao encolher, libera os do final. Arquivos vazios
    não ocupam bloco algum.
    """

    name = "indexada"

    @property
    def pointers_per_index_block(self) -> int:
        return self._device.block_size // POINTER_SIZE

    @property
    def max_file_size(self) -> int:
        return self.pointers_per_index_block * self._device.block_size

    def requirement(self, size: int) -> BlockRequirement:
        require_non_negative_int(size, "tamanho")
        data = ceil_div(size, self._device.block_size)
        return BlockRequirement(data_blocks=data, overhead_blocks=1 if data else 0)

    def data_blocks(self, extent: Extent, size: int) -> tuple[int, ...]:
        if extent.anchor is None:
            return ()
        raw = self._device.read(extent.anchor) or b""
        return tuple(
            int.from_bytes(raw[offset : offset + POINTER_SIZE], "big")
            for offset in range(0, len(raw), POINTER_SIZE)
        )

    def overhead_blocks(self, extent: Extent, size: int) -> tuple[int, ...]:
        return () if extent.anchor is None else (extent.anchor,)

    def resize(self, owner: int, extent: Extent, size: int, new_size: int) -> Extent:
        require_non_negative_int(new_size, "tamanho")
        if new_size > self.max_file_size:
            raise FileTooLarge(
                f"{format_bytes(new_size, exact=True)} excede o máximo de "
                f"{format_bytes(self.max_file_size)} da alocação indexada de nível "
                f"único ({self.pointers_per_index_block} ponteiros de "
                f"{POINTER_SIZE} B por bloco de índice)"
            )
        current = list(self.data_blocks(extent, size))
        wanted = self.requirement(new_size).data_blocks
        extra_data = max(0, wanted - len(current))
        needs_new_index = wanted > 0 and extent.anchor is None
        self._ensure_free(
            extra_data + int(needs_new_index),
            new_size,
            f"{extra_data} de dados" + (" + 1 de índice" if needs_new_index else ""),
        )

        # A partir daqui nada pode falhar: o espaço já foi verificado.
        if wanted == 0:
            self.release(owner, extent, size)
            return Extent()
        new_blocks = self._device.lowest_free(extra_data + int(needs_new_index))
        if needs_new_index:
            index_block = new_blocks.pop(0)
            self._device._claim(index_block, BlockKind.INDEX, owner)
        else:
            assert extent.anchor is not None
            index_block = extent.anchor
        for block in current[wanted:]:
            self._device._release(block, owner)
        for block in new_blocks:
            self._device._claim(block, BlockKind.DATA, owner)
        pointers = current[:wanted] + new_blocks
        table = b"".join(block.to_bytes(POINTER_SIZE, "big") for block in pointers)
        self._device._store(index_block, owner, len(table), table)
        return Extent(index_block)

    def release(self, owner: int, extent: Extent, size: int) -> None:
        for block in self.data_blocks(extent, size):
            self._device._release(block, owner)
        if extent.anchor is not None:
            self._device._release(extent.anchor, owner)

    def largest_new_file(self) -> int:
        data_blocks = max(0, self._device.free_count() - 1)  # 1 bloco vai ao índice
        return min(data_blocks * self._device.block_size, self.max_file_size)

    def external_fragmentation(self) -> ExternalFragmentation:
        return ExternalFragmentation(
            applicable=False,
            explanation=(
                "não se aplica à alocação indexada: os blocos de um arquivo não "
                "precisam ser contíguos, então blocos livres dispersos continuam "
                "utilizáveis por qualquer arquivo"
            ),
        )

    def compaction_advice(self) -> CompactionAdvice:
        return CompactionAdvice(
            needed=False,
            reason=(
                "na alocação indexada a dispersão dos blocos livres não impede "
                "nenhuma alocação; compactar não liberaria espaço"
            ),
        )
