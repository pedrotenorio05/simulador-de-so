"""SSD simplificado: páginas, blocos de apagamento, desgaste e wear leveling.

Um SSD não tem cabeça nem trilhas. A memória flash NAND é organizada em
**blocos de apagamento**, cada um com várias **páginas**:

- só se grava uma página **livre** (apagada), e as páginas de um bloco são
  gravadas em ordem;
- não se regrava uma página no lugar: a nova versão de um dado vai para outra
  página livre, e a antiga fica **inválida**;
- apagar é feito por **bloco inteiro**, e cada apagamento consome um ciclo de
  vida do bloco (programa/apaga, P/E). O desgaste é medido em apagamentos.

O modelo traz uma tradução simples de página lógica → página física (o papel
de uma FTL) e uma coleta de lixo mínima. Um bloco inteiro fica de folga
(*over-provisioning*): a capacidade lógica é ``(blocos − 1) × páginas``.

**Coleta de lixo.** Quando não há página livre, escolhe-se como vítima o
bloco com mais páginas inválidas (empate: menos apagado, depois menor
número). Suas páginas válidas vão para um buffer, o bloco é apagado e elas
são regravadas nele, liberando o espaço das inválidas.

**Políticas de desgaste:**

- **sem nivelamento:** grava no primeiro bloco (menor número) com página
  livre. Os blocos que guardam dados regravados com frequência ("quentes")
  são apagados sem parar, enquanto os de dados estáveis ("frios") nunca são.
- **com nivelamento:** combina duas técnicas.
  *Dinâmica* — grava no bloco com página livre de menor contagem de
  apagamentos. *Estática* — na coleta, se a vítima já foi apagada mais de
  ``threshold`` vezes além do bloco menos apagado, os dois trocam de
  conteúdo: os dados frios vão descansar no bloco gasto e o bloco pouco
  usado passa a receber os dados quentes. O preço é mais gravações internas
  (maior amplificação de escrita).

Amplificação de escrita = páginas gravadas na flash ÷ páginas pedidas pelo
sistema.

Este modelo é didático: não reproduz firmware real, FTL completo, coleta em
segundo plano, TRIM, cache, ECC nem retirada de blocos gastos. O limite de
ciclos (``endurance``) só é usado para relatar quanto da vida útil foi
consumida.
"""

from dataclasses import dataclass
from enum import Enum

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)

MAX_BLOCKS = 1024
MAX_PAGES_PER_BLOCK = 256
MAX_PAGE_SIZE = 64 * 1024


class WearPolicy(Enum):
    NONE = "sem nivelamento"
    LEVELING = "com nivelamento"

    @classmethod
    def parse(cls, text: str) -> "WearPolicy":
        aliases = {
            "none": cls.NONE,
            "nenhum": cls.NONE,
            "sem": cls.NONE,
            "leveling": cls.LEVELING,
            "nivelamento": cls.LEVELING,
            "com": cls.LEVELING,
        }
        try:
            return aliases[text.strip().lower()]
        except KeyError:
            raise InvalidArgument(
                f"política de desgaste desconhecida: {text!r} (opções: none, leveling)"
            ) from None


class PageState(Enum):
    FREE = "livre"
    VALID = "válida"
    INVALID = "inválida"


@dataclass(slots=True)
class _Page:
    state: PageState = PageState.FREE
    lpn: int | None = None
    data: bytes | None = None


class _Block:
    __slots__ = ("erase_count", "next_free", "pages")

    def __init__(self, pages: int) -> None:
        self.pages = [_Page() for _ in range(pages)]
        self.next_free = 0
        self.erase_count = 0

    def free(self) -> int:
        return len(self.pages) - self.next_free

    def invalid(self) -> int:
        return sum(1 for page in self.pages if page.state is PageState.INVALID)

    def valid(self) -> list[_Page]:
        return [page for page in self.pages if page.state is PageState.VALID]


@dataclass(frozen=True, slots=True)
class GarbageCollection:
    """Uma rodada de coleta de lixo."""

    victim: int
    relocated: int
    swapped_with: int | None = None  # nivelamento estático


@dataclass(frozen=True, slots=True)
class SsdWrite:
    lpn: int
    block: int
    page: int
    previous: tuple[int, int] | None
    collection: GarbageCollection | None


@dataclass(frozen=True, slots=True)
class SsdRead:
    lpn: int
    data: bytes | None
    location: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class SsdBlockInfo:
    index: int
    erase_count: int
    valid: int
    invalid: int
    free: int


@dataclass(frozen=True, slots=True)
class SsdStatus:
    policy: WearPolicy
    blocks: tuple[SsdBlockInfo, ...]
    pages_per_block: int
    page_size: int
    logical_pages: int
    endurance: int
    threshold: int
    host_writes: int
    flash_writes: int
    erases: int
    collections: int
    leveling_swaps: int

    @property
    def write_amplification(self) -> float:
        return self.flash_writes / self.host_writes if self.host_writes else 0.0

    @property
    def max_erase(self) -> int:
        return max(block.erase_count for block in self.blocks)

    @property
    def min_erase(self) -> int:
        return min(block.erase_count for block in self.blocks)

    @property
    def wear_spread(self) -> int:
        """Diferença de apagamentos entre o bloco mais e o menos desgastado."""
        return self.max_erase - self.min_erase

    @property
    def life_used(self) -> float:
        """Fração da vida útil consumida pelo bloco mais desgastado."""
        return self.max_erase / self.endurance


class Ssd:
    """SSD com ``blocks`` blocos de ``pages_per_block`` páginas de ``page_size`` B."""

    def __init__(
        self,
        blocks: int = 8,
        pages_per_block: int = 4,
        page_size: int = 4096,
        policy: WearPolicy = WearPolicy.NONE,
        *,
        threshold: int = 4,
        endurance: int = 1000,
    ) -> None:
        require_positive_int(blocks, "número de blocos")
        require_positive_int(pages_per_block, "páginas por bloco")
        require_positive_int(page_size, "tamanho da página")
        require_positive_int(threshold, "limiar de nivelamento")
        require_positive_int(endurance, "limite de ciclos")
        if blocks < 2:
            raise InvalidArgument("o SSD precisa de ao menos 2 blocos (1 é de folga)")
        if (
            blocks > MAX_BLOCKS
            or pages_per_block > MAX_PAGES_PER_BLOCK
            or page_size > MAX_PAGE_SIZE
        ):
            raise InvalidArgument(
                f"SSD grande demais (máximo: {MAX_BLOCKS} blocos de "
                f"{MAX_PAGES_PER_BLOCK} páginas de {MAX_PAGE_SIZE} B)"
            )
        self._blocks = [_Block(pages_per_block) for _ in range(blocks)]
        self._pages_per_block = pages_per_block
        self._page_size = page_size
        self._policy = policy
        self._threshold = threshold
        self._endurance = endurance
        self._map: dict[int, tuple[int, int]] = {}
        self._host_writes = 0
        self._flash_writes = 0
        self._erases = 0
        self._collections = 0
        self._swaps = 0

    @property
    def logical_pages(self) -> int:
        return (len(self._blocks) - 1) * self._pages_per_block

    @property
    def policy(self) -> WearPolicy:
        return self._policy

    # --- operações ------------------------------------------------------------

    def write(self, lpn: int, data: bytes | None = None) -> SsdWrite:
        """Grava a página lógica ``lpn`` numa página física livre."""
        self.validate_lpn(lpn)
        if data is not None and len(data) > self._page_size:
            raise InvalidArgument(
                f"dados de {len(data)} B não cabem numa página de {self._page_size} B"
            )
        self._host_writes += 1
        previous = self._map.get(lpn)
        if previous is not None:
            block, page = previous
            self._blocks[block].pages[page].state = PageState.INVALID
        collection = None
        target = self._choose_block()
        if target is None:
            collection = self._collect()
            target = self._choose_block()
            assert target is not None  # a vítima tinha ao menos uma página inválida
        block, page = self._program(target, lpn, data)
        return SsdWrite(lpn, block, page, previous, collection)

    def read(self, lpn: int) -> SsdRead:
        self.validate_lpn(lpn)
        location = self._map.get(lpn)
        if location is None:
            return SsdRead(lpn, None, None)
        block, page = location
        return SsdRead(lpn, self._blocks[block].pages[page].data, location)

    # --- consultas --------------------------------------------------------------

    def status(self) -> SsdStatus:
        return SsdStatus(
            policy=self._policy,
            blocks=tuple(
                SsdBlockInfo(
                    index=i,
                    erase_count=b.erase_count,
                    valid=len(b.valid()),
                    invalid=b.invalid(),
                    free=b.free(),
                )
                for i, b in enumerate(self._blocks)
            ),
            pages_per_block=self._pages_per_block,
            page_size=self._page_size,
            logical_pages=self.logical_pages,
            endurance=self._endurance,
            threshold=self._threshold,
            host_writes=self._host_writes,
            flash_writes=self._flash_writes,
            erases=self._erases,
            collections=self._collections,
            leveling_swaps=self._swaps,
        )

    def page_state(self, block: int, page: int) -> PageState:
        return self._blocks[block].pages[page].state

    def check(self) -> list[str]:
        """Invariantes do mapeamento e das páginas; lista vazia se íntegro."""
        problems: list[str] = []
        for lpn, (block_index, position) in self._map.items():
            entry = self._blocks[block_index].pages[position]
            if entry.state is not PageState.VALID or entry.lpn != lpn:
                problems.append(
                    f"página lógica {lpn} aponta para ({block_index}, {position}), "
                    "que não a contém"
                )
        valid = 0
        for index, block in enumerate(self._blocks):
            for position, entry in enumerate(block.pages):
                programmed = position < block.next_free
                if programmed == (entry.state is PageState.FREE):
                    problems.append(f"bloco {index}: página {position} fora de ordem")
                if entry.state is PageState.VALID:
                    valid += 1
                    mapped = None if entry.lpn is None else self._map.get(entry.lpn)
                    if mapped != (index, position):
                        problems.append(f"bloco {index}: página {position} válida órfã")
        if valid != len(self._map):
            problems.append(f"{valid} páginas válidas para {len(self._map)} mapeadas")
        return problems

    # --- auxiliares ---------------------------------------------------------------

    def validate_lpn(self, lpn: int) -> None:
        require_non_negative_int(lpn, "página lógica")
        if lpn >= self.logical_pages:
            raise InvalidArgument(
                f"página lógica {lpn} fora do SSD (0 a {self.logical_pages - 1})"
            )

    def _choose_block(self) -> int | None:
        candidates = [i for i, b in enumerate(self._blocks) if b.free()]
        if not candidates:
            return None
        if self._policy is WearPolicy.NONE:
            return candidates[0]
        return min(candidates, key=lambda i: (self._blocks[i].erase_count, i))

    def _program(self, index: int, lpn: int, data: bytes | None) -> tuple[int, int]:
        block = self._blocks[index]
        position = block.next_free
        block.pages[position] = _Page(PageState.VALID, lpn, data)
        block.next_free += 1
        self._map[lpn] = (index, position)
        self._flash_writes += 1
        return index, position

    def _erase(self, index: int) -> list[_Page]:
        """Apaga o bloco e devolve as páginas válidas que estavam nele."""
        block = self._blocks[index]
        survivors = block.valid()
        block.pages = [_Page() for _ in range(self._pages_per_block)]
        block.next_free = 0
        block.erase_count += 1
        self._erases += 1
        return survivors

    def _collect(self) -> GarbageCollection:
        self._collections += 1
        dirty = [i for i, b in enumerate(self._blocks) if b.invalid()]
        victim = max(
            dirty,
            key=lambda i: (self._blocks[i].invalid(), -self._blocks[i].erase_count, -i),
        )
        if self._policy is WearPolicy.LEVELING:
            coldest = min(
                (i for i in range(len(self._blocks)) if i != victim),
                key=lambda i: (self._blocks[i].erase_count, i),
            )
            gap = self._blocks[victim].erase_count - self._blocks[coldest].erase_count
            if gap > self._threshold:
                hot = self._erase(victim)
                cold = self._erase(coldest)
                for page in cold:  # dados frios descansam no bloco gasto
                    assert page.lpn is not None
                    self._program(victim, page.lpn, page.data)
                for page in hot:  # dados quentes vão para o bloco pouco usado
                    assert page.lpn is not None
                    self._program(coldest, page.lpn, page.data)
                self._swaps += 1
                return GarbageCollection(victim, len(hot) + len(cold), coldest)
        survivors = self._erase(victim)
        for page in survivors:
            assert page.lpn is not None
            self._program(victim, page.lpn, page.data)
        return GarbageCollection(victim, len(survivors))
