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

Estratégias disponíveis: :class:`IndexedAllocation` e
:class:`ContiguousAllocation`. A encadeada não está implementada.
"""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import ClassVar

from simulador_so.config import AllocationMethod
from simulador_so.domain.errors import (
    CompactionNotApplicable,
    FileTooLarge,
    FragmentedSpace,
    NoSpace,
)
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
    """Avaliação de fragmentação externa segundo a estratégia em uso.

    Quando aplicável, traz a distribuição do espaço livre: total de blocos
    livres, em quantos trechos contíguos ele está dividido e o tamanho do
    maior trecho. ``unusable_share`` é a fração do espaço livre que fica
    fora do maior trecho — um pedido contíguo nunca pode usá-la de uma vez.
    """

    applicable: bool
    explanation: str
    free_blocks: int = 0
    free_runs: int = 0
    largest_free_run: int = 0

    @property
    def unusable_share(self) -> float:
        if not self.applicable or self.free_blocks == 0:
            return 0.0
        return 1 - self.largest_free_run / self.free_blocks


@dataclass(frozen=True, slots=True)
class CompactionAdvice:
    needed: bool
    reason: str


@dataclass(frozen=True, slots=True)
class AllocatedFile:
    """O que a compactação precisa saber de cada arquivo."""

    owner: int
    extent: Extent
    size: int


@dataclass(frozen=True, slots=True)
class CompactionMove:
    """Arquivo movido pela compactação: blocos antes e depois."""

    owner: int
    old_blocks: tuple[int, ...]
    new_blocks: tuple[int, ...]
    new_extent: Extent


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

    @abstractmethod
    def compact(self, files: Sequence[AllocatedFile]) -> list[CompactionMove]:
        """Reorganiza os blocos e devolve os arquivos que mudaram de lugar.

        O chamador deve atualizar o ``Extent`` de cada arquivo movido. Se a
        estratégia não se beneficia de compactação, lança
        ``CompactionNotApplicable`` sem alterar nada.
        """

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

    def compact(self, files: Sequence[AllocatedFile]) -> list[CompactionMove]:
        raise CompactionNotApplicable(
            "compactação não se aplica à alocação indexada: blocos livres "
            "dispersos já podem ser usados por qualquer arquivo"
        )


class ContiguousAllocation(AllocationStrategy):
    """Alocação contígua.

    Cada arquivo ocupa um trecho de blocos consecutivos; o inode guarda o
    primeiro bloco, e o tamanho lógico determina quantos seguem. Não há
    blocos de controle.

    - **Escolha (first-fit):** o primeiro trecho livre, a partir do início do
      disco, com blocos suficientes.
    - **Crescer:** se os blocos logo após o arquivo estiverem livres, ele se
      estende no lugar; senão é realocado para o primeiro trecho que caiba,
      contando os próprios blocos como livres. O conteúdo já gravado é levado
      junto.
    - **Encolher:** libera os blocos do final; o início não muda.

    Aqui existe **fragmentação externa**: o espaço livre pode estar dividido
    em trechos pequenos, de modo que um pedido falha (``FragmentedSpace``)
    mesmo havendo blocos livres suficientes no total. A compactação resolve
    isso movendo os arquivos para o início do disco.
    """

    name = "contígua"

    @property
    def max_file_size(self) -> int:
        allocatable = self._device.total_blocks - self._device.reserved_blocks
        return allocatable * self._device.block_size

    def requirement(self, size: int) -> BlockRequirement:
        require_non_negative_int(size, "tamanho")
        return BlockRequirement(
            data_blocks=ceil_div(size, self._device.block_size), overhead_blocks=0
        )

    def data_blocks(self, extent: Extent, size: int) -> tuple[int, ...]:
        if extent.anchor is None:
            return ()
        count = ceil_div(size, self._device.block_size)
        return tuple(range(extent.anchor, extent.anchor + count))

    def overhead_blocks(self, extent: Extent, size: int) -> tuple[int, ...]:
        return ()

    def resize(self, owner: int, extent: Extent, size: int, new_size: int) -> Extent:
        require_non_negative_int(new_size, "tamanho")
        if new_size > self.max_file_size:
            raise FileTooLarge(
                f"{format_bytes(new_size, exact=True)} excede a capacidade alocável "
                f"do disco ({format_bytes(self.max_file_size)})"
            )
        current = self.data_blocks(extent, size)
        wanted = self.requirement(new_size).data_blocks

        # Encolher (ou manter): libera o final; a posição não muda.
        if wanted <= len(current):
            for block in current[wanted:]:
                self._device._release(block, owner)
            return Extent(extent.anchor) if wanted else Extent()

        # Crescer no lugar, se os blocos seguintes estiverem livres.
        if current:
            following = range(current[-1] + 1, current[0] + wanted)
            if following.stop <= self._device.total_blocks and all(
                self._is_free(block) for block in following
            ):
                for block in following:
                    self._device._claim(block, BlockKind.DATA, owner)
                return Extent(current[0])

        # Realocar: valida tudo antes de mexer em qualquer bloco.
        own = set(current)
        start = self._first_fit(wanted, own=own)
        if start is None:
            self._raise_no_space(wanted, new_size, own=own)
        assert start is not None
        saved = [self._device.info(block) for block in current]
        for block in current:
            self._device._release(block, owner)
        for offset in range(wanted):
            self._device._claim(start + offset, BlockKind.DATA, owner)
        for offset, info in enumerate(saved):
            self._device._store(
                start + offset,
                owner,
                info.used_bytes,
                info.data,
                checksum=info.checksum,
            )
        return Extent(start)

    def release(self, owner: int, extent: Extent, size: int) -> None:
        for block in self.data_blocks(extent, size):
            self._device._release(block, owner)

    def largest_new_file(self) -> int:
        runs = self._device.free_runs()
        largest = max((length for _, length in runs), default=0)
        return largest * self._device.block_size

    def external_fragmentation(self) -> ExternalFragmentation:
        runs = self._device.free_runs()
        free = sum(length for _, length in runs)
        largest = max((length for _, length in runs), default=0)
        if len(runs) <= 1:
            explanation = (
                "nenhuma: o espaço livre está em um único trecho contíguo"
                if runs
                else "nenhuma: não há espaço livre"
            )
        else:
            explanation = (
                f"{free} blocos livres divididos em {len(runs)} trechos; o maior tem "
                f"{largest} blocos, então um arquivo de mais de "
                f"{format_bytes(largest * self._device.block_size)} não cabe, embora "
                f"o total livre seja {format_bytes(free * self._device.block_size)}"
            )
        return ExternalFragmentation(
            applicable=True,
            explanation=explanation,
            free_blocks=free,
            free_runs=len(runs),
            largest_free_run=largest,
        )

    def compaction_advice(self) -> CompactionAdvice:
        runs = self._device.free_runs()
        if len(runs) <= 1:
            return CompactionAdvice(
                needed=False,
                reason="o espaço livre já está em um único trecho contíguo",
            )
        free = sum(length for _, length in runs)
        largest = max(length for _, length in runs)
        return CompactionAdvice(
            needed=True,
            reason=(
                f"o espaço livre está dividido em {len(runs)} trechos; compactar "
                f"juntaria os {free} blocos livres num só trecho (hoje o maior tem "
                f"{largest})"
            ),
        )

    def compact(self, files: Sequence[AllocatedFile]) -> list[CompactionMove]:
        """Desloca os arquivos para o início do disco, mantendo a ordem atual.

        Cada arquivo vai para logo depois do anterior (ou dos blocos
        reservados). Como todo destino fica antes ou na mesma posição da
        origem, mover bloco a bloco do início para o fim nunca sobrescreve um
        bloco ainda não movido. O plano é calculado inteiro antes da primeira
        movimentação.
        """
        allocated = sorted(
            (f for f in files if f.extent.anchor is not None),
            key=lambda f: f.extent.anchor or 0,
        )
        plan: list[CompactionMove] = []
        cursor = self._device.reserved_blocks
        for file in allocated:
            old = self.data_blocks(file.extent, file.size)
            new = tuple(range(cursor, cursor + len(old)))
            if new != old:
                plan.append(CompactionMove(file.owner, old, new, Extent(cursor)))
            cursor += len(old)
        for move in plan:
            for source, target in zip(move.old_blocks, move.new_blocks, strict=True):
                if source != target:
                    self._device._move(source, target)
        return plan

    def _is_free(self, block: int) -> bool:
        return self._device.info(block).kind is BlockKind.FREE

    def _runs(self, own: set[int]) -> list[tuple[int, int]]:
        """Trechos de blocos livres ou do próprio arquivo, como (início, tamanho)."""
        runs: list[tuple[int, int]] = []
        start: int | None = None
        for index in range(self._device.reserved_blocks, self._device.total_blocks):
            if index in own or self._is_free(index):
                start = index if start is None else start
            elif start is not None:
                runs.append((start, index - start))
                start = None
        if start is not None:
            runs.append((start, self._device.total_blocks - start))
        return runs

    def _first_fit(self, count: int, *, own: set[int]) -> int | None:
        """Início do primeiro trecho com ``count`` blocos livres ou do próprio
        arquivo (que serão liberados antes da realocação)."""
        for start, length in self._runs(own):
            if length >= count:
                return start
        return None

    def _raise_no_space(self, wanted: int, new_size: int, *, own: set[int]) -> None:
        available = self._device.free_count() + len(own)
        size_text = format_bytes(new_size, exact=True)
        if available < wanted:
            raise NoSpace(
                f"espaço insuficiente para {size_text}: são necessários {wanted} "
                f"blocos livres contíguos, há {available} livres no total"
            )
        largest = max((length for _, length in self._runs(own)), default=0)
        raise FragmentedSpace(
            f"fragmentação externa: {size_text} precisa de {wanted} blocos "
            f"contíguos; há {available} livres no total, mas o maior trecho livre "
            f"tem {largest} (compacte o disco com fs_compact)"
        )


STRATEGIES: dict[AllocationMethod, type[AllocationStrategy]] = {
    AllocationMethod.INDEXED: IndexedAllocation,
    AllocationMethod.CONTIGUOUS: ContiguousAllocation,
}


def build_strategy(method: AllocationMethod, device: BlockDevice) -> AllocationStrategy:
    return STRATEGIES[method](device)
