"""Paginação sob demanda, page fault, swap e substituição de páginas.

Cada processo comum tem um **espaço de endereçamento lógico** dividido em
páginas de tamanho fixo. A **tabela de páginas** diz, para cada página
lógica, em que moldura ela está ou que ela não está residente. Nenhuma
página é carregada na criação: ela entra na RAM no primeiro acesso
(paginação sob demanda).

Tradução de um endereço lógico ``e`` com páginas de ``P`` bytes::

    página = e // P        deslocamento = e % P
    endereço físico = moldura × P + deslocamento

Um endereço fora do espaço do processo é uma **violação de proteção**
(:class:`InvalidAddress`). Um endereço válido cuja página não está residente
causa um **page fault**, que o gerenciador trata (§7.4):

1. procura uma moldura livre (a de menor número);
2. se não houver, escolhe uma vítima pela política de substituição;
3. se a vítima foi modificada (*dirty*), grava-a no swap; uma vítima limpa
   já tem cópia válida no swap ou nunca teve conteúdo, e é só descartada;
4. marca a vítima como ausente na tabela do dono;
5. carrega a página pedida: do swap, se ela já foi salva lá, ou zerada, se
   é o primeiro acesso;
6. atualiza a tabela e as estatísticas.

Antes de alterar qualquer coisa, o tratamento confirma que há slot de swap
para a vítima. Se o swap estiver cheio, nada muda.

Políticas de substituição:

- **LRU**: a vítima é a página residente usada há mais tempo. O "tempo" é um
  contador lógico que avança a cada acesso, sem relógio real. Como cada
  acesso recebe um valor único, não há empates; mesmo assim a escolha usa
  ``(último uso, número da moldura)``, que é determinística por construção;
- **Segunda Chance** (relógio): um ponteiro percorre as molduras em ordem.
  Página com o bit de referência ligado ganha uma segunda chance (o bit é
  desligado e o ponteiro avança); a primeira com o bit desligado é a vítima.

Cada página conserva o seu slot de swap depois de voltar para a RAM. Enquanto
ela não for modificada, a cópia no swap continua válida e uma nova remoção
não precisa regravá-la. O conteúdo das páginas não é simulado byte a byte:
cada página tem um número de **versão**, que sobe a cada escrita e viaja com
ela pelo swap. Isso permite verificar que nenhuma modificação se perde.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from simulador_so.config import MemoryConfig
from simulador_so.domain.errors import (
    InvalidAddress,
    InvalidArgument,
    PageFault,
    SwapFull,
    UnknownAddressSpace,
)
from simulador_so.domain.units import ceil_div, format_bytes
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)

MAX_SPACE_SIZE = 1024 * 1024
"""Maior espaço lógico por processo (1 MiB)."""


class ReplacementPolicy(Enum):
    LRU = "lru"
    SECOND_CHANCE = "segunda-chance"

    @classmethod
    def parse(cls, text: str) -> "ReplacementPolicy":
        normalized = text.strip().lower().replace("_", "-").replace(" ", "-")
        for policy in cls:
            if policy.value == normalized:
                return policy
        options = ", ".join(p.value for p in cls)
        raise InvalidArgument(f"política desconhecida: {text!r} (opções: {options})")


@dataclass(slots=True)
class _Entry:
    """Entrada (mutável) da tabela de páginas."""

    frame: int | None = None
    dirty: bool = False
    referenced: bool = False
    last_use: int = 0
    swap_slot: int | None = None
    version: int = 0


@dataclass(slots=True)
class _Space:
    pid: int
    size: int
    entries: list[_Entry]


@dataclass(slots=True)
class Counters:
    accesses: int = 0
    hits: int = 0
    faults: int = 0
    evictions: int = 0
    page_outs: int = 0
    page_ins: int = 0

    def copy(self) -> "Counters":
        return Counters(
            self.accesses,
            self.hits,
            self.faults,
            self.evictions,
            self.page_outs,
            self.page_ins,
        )


@dataclass(frozen=True, slots=True)
class PageInfo:
    page: int
    frame: int | None
    dirty: bool
    referenced: bool
    last_use: int
    swap_slot: int | None
    version: int

    @property
    def present(self) -> bool:
        return self.frame is not None


@dataclass(frozen=True, slots=True)
class SpaceInfo:
    pid: int
    size: int
    page_size: int
    pages: tuple[PageInfo, ...]
    counters: Counters

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def internal_fragmentation(self) -> int:
        """Bytes sem uso na última página do espaço lógico."""
        return self.page_count * self.page_size - self.size

    @property
    def resident(self) -> int:
        return sum(1 for page in self.pages if page.present)


@dataclass(frozen=True, slots=True)
class Translation:
    pid: int
    address: int
    page: int
    offset: int
    frame: int
    physical: int


@dataclass(frozen=True, slots=True)
class Eviction:
    pid: int
    page: int
    frame: int
    saved_to_swap: bool
    """``True`` se a página estava modificada e foi gravada no swap agora."""
    swap_slot: int | None


@dataclass(frozen=True, slots=True)
class AccessResult:
    translation: Translation
    write: bool
    fault: bool
    eviction: Eviction | None = None
    loaded_from_swap: int | None = None
    """Slot de onde a página veio, num page fault com page-in."""
    tick: int = 0


@dataclass(frozen=True, slots=True)
class FrameInfo:
    frame: int
    pid: int | None
    page: int | None
    dirty: bool = False
    referenced: bool = False
    last_use: int = 0


Publisher = Callable[..., object]


@dataclass(slots=True)
class _Plan:
    """O que um page fault vai fazer, decidido antes de alterar o estado."""

    frame: int
    victim: tuple[_Space, int] | None = None
    save_slot: int | None = None
    hand: int = 0
    cleared: list[_Entry] = field(default_factory=list)


class PagingManager:
    def __init__(
        self,
        config: MemoryConfig,
        publish: Publisher | None = None,
        policy: ReplacementPolicy = ReplacementPolicy.LRU,
    ) -> None:
        self._page_size = config.page_size
        self._frames: dict[int, tuple[int, int] | None] = {
            config.first_frame + i: None for i in range(config.frame_count)
        }
        self._order = tuple(self._frames)
        self._swap: list[tuple[int, int, int] | None] = [None] * config.swap_slots
        self._spaces: dict[int, _Space] = {}
        self._policy = policy
        self._tick = 0
        self._hand = 0
        self._totals = Counters()
        self._counters: dict[int, Counters] = {}
        self._publish: Publisher = publish or (lambda kind, **data: None)

    # --- consultas ---------------------------------------------------------------

    @property
    def page_size(self) -> int:
        return self._page_size

    @property
    def policy(self) -> ReplacementPolicy:
        return self._policy

    @property
    def totals(self) -> Counters:
        return self._totals.copy()

    @property
    def tick(self) -> int:
        return self._tick

    def pids(self) -> tuple[int, ...]:
        return tuple(sorted(self._spaces))

    def space(self, pid: int) -> SpaceInfo:
        space = self._space(pid)
        return SpaceInfo(
            pid,
            space.size,
            self._page_size,
            tuple(_page_info(i, e) for i, e in enumerate(space.entries)),
            self._counters[pid].copy(),
        )

    def frames(self) -> tuple[FrameInfo, ...]:
        infos = []
        for frame, owner in self._frames.items():
            if owner is None:
                infos.append(FrameInfo(frame, None, None))
            else:
                pid, page = owner
                entry = self._spaces[pid].entries[page]
                infos.append(
                    FrameInfo(
                        frame, pid, page, entry.dirty, entry.referenced, entry.last_use
                    )
                )
        return tuple(infos)

    def swap_usage(self) -> tuple[int, int]:
        """(slots ocupados, total de slots)."""
        used = sum(1 for slot in self._swap if slot is not None)
        return used, len(self._swap)

    def swap_slots(self) -> tuple[tuple[int, int, int, int], ...]:
        """Slots ocupados: (slot, pid, página, versão salva)."""
        return tuple(
            (slot, *content)
            for slot, content in enumerate(self._swap)
            if content is not None
        )

    def translate(self, pid: int, address: int) -> Translation:
        """Tradução pura, sem acesso: não altera o LRU nem carrega páginas.

        Falha com :class:`PageFault` se a página não estiver residente.
        """
        space = self._space(pid)
        page, offset = self._split(space, address)
        entry = space.entries[page]
        if entry.frame is None:
            raise PageFault(
                f"page fault: a página {page} do processo {pid} não está residente "
                f"(endereço lógico {address}, deslocamento {offset})"
            )
        return self._translation(pid, address, page, offset, entry.frame)

    def check(self) -> None:
        """Invariantes: cada moldura tem no máximo uma página, tabelas e mapa de
        molduras concordam, e cada slot de swap pertence à página que o cita."""
        resident: set[tuple[int, int]] = set()
        for frame, owner in self._frames.items():
            if owner is None:
                continue
            assert owner not in resident, f"página em duas molduras: {owner}"
            resident.add(owner)
            pid, page = owner
            assert self._spaces[pid].entries[page].frame == frame, (frame, owner)
        for pid, space in self._spaces.items():
            for page, entry in enumerate(space.entries):
                if entry.frame is not None:
                    assert self._frames[entry.frame] == (pid, page), (pid, page)
                else:
                    assert not entry.dirty, (
                        f"página ausente marcada como modificada: {pid}/{page}"
                    )
                if entry.swap_slot is not None:
                    content = self._swap[entry.swap_slot]
                    assert content is not None and content[:2] == (pid, page)
                    if entry.frame is None:
                        assert content[2] == entry.version, "versão perdida no swap"
        for slot, content in enumerate(self._swap):
            if content is not None:
                pid, page, _ = content
                assert self._spaces[pid].entries[page].swap_slot == slot

    # --- alterações ------------------------------------------------------------------

    def set_policy(self, policy: ReplacementPolicy) -> None:
        self._policy = policy

    def create(self, pid: int, size: int) -> SpaceInfo:
        require_positive_int(pid, "PID")
        require_positive_int(size, "tamanho do espaço lógico")
        if pid in self._spaces:
            raise InvalidArgument(f"o processo {pid} já tem espaço de endereçamento")
        if size > MAX_SPACE_SIZE:
            raise InvalidArgument(
                f"espaço lógico acima do limite de {format_bytes(MAX_SPACE_SIZE)}"
            )
        pages = ceil_div(size, self._page_size)
        self._spaces[pid] = _Space(pid, size, [_Entry() for _ in range(pages)])
        self._counters[pid] = Counters()
        self._publish("space_created", pid=pid, size=size, pages=pages)
        return self.space(pid)

    def destroy(self, pid: int) -> SpaceInfo:
        info = self.space(pid)
        space = self._spaces.pop(pid)
        for entry in space.entries:
            if entry.frame is not None:
                self._frames[entry.frame] = None
            if entry.swap_slot is not None:
                self._swap[entry.swap_slot] = None
        del self._counters[pid]
        self._publish("space_destroyed", pid=pid)
        return info

    def access(self, pid: int, address: int, *, write: bool = False) -> AccessResult:
        space = self._space(pid)
        page, offset = self._split(space, address)
        entry = space.entries[page]
        counters = self._counters[pid]
        if entry.frame is not None:
            self._tick += 1
            self._touch(entry, write)
            for c in (counters, self._totals):
                c.accesses += 1
                c.hits += 1
            return AccessResult(
                self._translation(pid, address, page, offset, entry.frame),
                write,
                fault=False,
                tick=self._tick,
            )
        plan = self._plan_fault()  # pode falhar (swap cheio) sem alterar nada
        self._tick += 1
        self._publish("page_fault", pid=pid, page=page, write=write)
        eviction = self._evict(plan)
        loaded = entry.swap_slot
        if loaded is not None:
            content = self._swap[loaded]
            assert content is not None and content[:2] == (pid, page)
            entry.version = content[2]
            self._publish(
                "page_in", pid=pid, page=page, slot=loaded, size=self._page_size
            )
        entry.frame = plan.frame
        self._frames[plan.frame] = (pid, page)
        entry.dirty = False
        self._touch(entry, write)
        for c in (counters, self._totals):
            c.accesses += 1
            c.faults += 1
            if loaded is not None:
                c.page_ins += 1
        return AccessResult(
            self._translation(pid, address, page, offset, plan.frame),
            write,
            fault=True,
            eviction=eviction,
            loaded_from_swap=loaded,
            tick=self._tick,
        )

    # --- auxiliares ------------------------------------------------------------------

    def _space(self, pid: int) -> _Space:
        try:
            return self._spaces[pid]
        except KeyError:
            raise UnknownAddressSpace(
                f"o processo {pid} não tem espaço de endereçamento (use mem_create)"
            ) from None

    def _split(self, space: _Space, address: int) -> tuple[int, int]:
        require_non_negative_int(address, "endereço lógico")
        if address >= space.size:
            raise InvalidAddress(
                f"violação de proteção: o endereço lógico {address} está fora do "
                f"espaço do processo {space.pid} (0 a {space.size - 1})"
            )
        return divmod(address, self._page_size)

    def _translation(
        self, pid: int, address: int, page: int, offset: int, frame: int
    ) -> Translation:
        assert 0 <= offset < self._page_size
        return Translation(
            pid, address, page, offset, frame, frame * self._page_size + offset
        )

    def _touch(self, entry: _Entry, write: bool) -> None:
        entry.last_use = self._tick
        entry.referenced = True
        if write:
            entry.dirty = True
            entry.version += 1

    def _plan_fault(self) -> _Plan:
        for frame in self._order:
            if self._frames[frame] is None:
                return _Plan(frame, hand=self._hand)
        plan = (
            self._plan_lru()
            if self._policy is ReplacementPolicy.LRU
            else self._plan_second_chance()
        )
        assert plan.victim is not None
        space, page = plan.victim
        entry = space.entries[page]
        if entry.dirty and entry.swap_slot is None:
            plan.save_slot = self._free_slot()
        elif entry.dirty:
            plan.save_slot = entry.swap_slot
        return plan

    def _plan_lru(self) -> _Plan:
        def last_use(frame: int) -> tuple[int, int]:
            owner = self._frames[frame]
            assert owner is not None
            return self._spaces[owner[0]].entries[owner[1]].last_use, frame

        frame = min(self._order, key=last_use)
        return self._victim_plan(frame, self._hand)

    def _plan_second_chance(self) -> _Plan:
        hand = self._hand
        visited: set[int] = set()  # molduras que já ganharam a segunda chance
        cleared: list[_Entry] = []
        while True:
            frame = self._order[hand]
            owner = self._frames[frame]
            assert owner is not None
            entry = self._spaces[owner[0]].entries[owner[1]]
            if entry.referenced and frame not in visited:
                visited.add(frame)
                cleared.append(entry)
                hand = (hand + 1) % len(self._order)
                continue
            plan = self._victim_plan(frame, (hand + 1) % len(self._order))
            plan.cleared = cleared
            return plan

    def _victim_plan(self, frame: int, hand: int) -> _Plan:
        owner = self._frames[frame]
        assert owner is not None
        return _Plan(frame, victim=(self._spaces[owner[0]], owner[1]), hand=hand)

    def _free_slot(self) -> int:
        for slot, content in enumerate(self._swap):
            if content is None:
                return slot
        raise SwapFull(
            f"swap cheio ({len(self._swap)} slots): não há onde salvar a página "
            "modificada escolhida como vítima; nada foi alterado"
        )

    def _evict(self, plan: _Plan) -> Eviction | None:
        for entry in plan.cleared:
            entry.referenced = False
        self._hand = plan.hand
        if plan.victim is None:
            return None
        space, page = plan.victim
        entry = space.entries[page]
        saved = plan.save_slot is not None
        if plan.save_slot is not None:
            self._swap[plan.save_slot] = (space.pid, page, entry.version)
            entry.swap_slot = plan.save_slot
            self._publish(
                "page_out",
                pid=space.pid,
                page=page,
                slot=plan.save_slot,
                size=self._page_size,
            )
        entry.frame = None
        entry.dirty = False
        entry.referenced = False
        self._frames[plan.frame] = None
        for c in (self._counters[space.pid], self._totals):
            c.evictions += 1
            if saved:
                c.page_outs += 1
        self._publish(
            "page_evicted",
            pid=space.pid,
            page=page,
            frame=plan.frame,
            saved=saved,
        )
        return Eviction(space.pid, page, plan.frame, saved, entry.swap_slot)


def _page_info(page: int, entry: _Entry) -> PageInfo:
    return PageInfo(
        page,
        entry.frame,
        entry.dirty,
        entry.referenced,
        entry.last_use,
        entry.swap_slot,
        entry.version,
    )
