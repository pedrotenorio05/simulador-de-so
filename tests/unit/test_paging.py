"""Paginação, page fault, swap e substituição (§7.3–7.5; §7.6, itens 4 a 9)."""

import random
from collections import OrderedDict

import pytest

from simulador_so.config import MemoryConfig, paged_memory
from simulador_so.domain.errors import (
    InvalidAddress,
    InvalidArgument,
    PageFault,
    SwapFull,
    UnknownAddressSpace,
)
from simulador_so.domain.units import KIB
from simulador_so.memory.paging import PagingManager, ReplacementPolicy

PAGE = 4 * KIB


def manager(
    frames: int = 4,
    swap: int = 64,
    policy: ReplacementPolicy = ReplacementPolicy.LRU,
) -> PagingManager:
    return PagingManager(paged_memory(PAGE, frames, swap), policy=policy)


def resident(m: PagingManager, pid: int) -> dict[int, int]:
    return {p.page: p.frame for p in m.space(pid).pages if p.frame is not None}


# --- item 4: páginas e fragmentação interna -----------------------------------------


def test_ten_kib_process_needs_three_pages_and_wastes_two_kib() -> None:
    info = manager().create(1, 10 * KIB)
    assert (info.page_count, info.internal_fragmentation) == (3, 2 * KIB)
    assert info.resident == 0  # paginação sob demanda


@pytest.mark.parametrize(
    ("size", "pages", "waste"),
    [(1, 1, PAGE - 1), (PAGE, 1, 0), (PAGE + 1, 2, PAGE - 1), (8 * KIB, 2, 0)],
)
def test_page_count_and_internal_fragmentation(
    size: int, pages: int, waste: int
) -> None:
    info = manager().create(1, size)
    assert (info.page_count, info.internal_fragmentation) == (pages, waste)


# --- item 5: tradução -----------------------------------------------------------------


def test_translation_of_a_present_page() -> None:
    m = manager()
    m.create(1, 10 * KIB)
    m.access(1, 5000)  # página 1 → primeira moldura livre (4)
    t = m.translate(1, 5000)
    assert (t.page, t.offset, t.frame) == (1, 904, 4)
    assert t.physical == 4 * PAGE + 904
    m.check()


def test_frames_use_physical_numbering() -> None:
    config = MemoryConfig()
    m = PagingManager(config)
    m.create(1, 4 * PAGE)
    frames = [m.access(1, page * PAGE).translation.frame for page in range(4)]
    assert frames == [4, 5, 6, 7]
    assert all(frame * PAGE >= config.frames_start for frame in frames)


def test_translate_does_not_touch_lru_state() -> None:
    m = manager()
    m.create(1, 2 * PAGE)
    m.access(1, 0)
    before = m.space(1)
    m.translate(1, 0)
    assert m.space(1) == before and m.tick == 1


# --- item 6: page fault × endereço inválido ----------------------------------------


def test_absent_page_is_a_page_fault_not_an_address_error() -> None:
    m = manager()
    m.create(1, 10 * KIB)
    with pytest.raises(PageFault, match="página 2 do processo 1 não está residente"):
        m.translate(1, 9000)
    result = m.access(1, 9000)
    assert result.fault and result.translation.page == 2


@pytest.mark.parametrize("address", [10 * KIB, 12 * KIB, 10**9])
def test_address_outside_the_space_is_a_protection_error(address: int) -> None:
    m = manager()
    m.create(1, 10 * KIB)
    with pytest.raises(InvalidAddress, match="violação de proteção"):
        m.access(1, address)
    with pytest.raises(InvalidAddress):
        m.translate(1, address)
    assert m.totals.accesses == 0


def test_last_byte_of_the_space_is_valid() -> None:
    m = manager()
    m.create(1, 10 * KIB)
    assert m.access(1, 10 * KIB - 1).translation.offset == 2 * KIB - 1


def test_unknown_process_and_invalid_creation() -> None:
    m = manager()
    with pytest.raises(UnknownAddressSpace):
        m.access(9, 0)
    m.create(1, PAGE)
    with pytest.raises(InvalidArgument, match="já tem"):
        m.create(1, PAGE)
    for pid, size in ((0, PAGE), (2, 0), (3, 2 * 1024 * 1024)):
        with pytest.raises(InvalidArgument):
            m.create(pid, size)


# --- item 7: LRU -----------------------------------------------------------------


def test_lru_evicts_the_least_recently_used_page() -> None:
    m = manager(frames=3)
    m.create(1, 5 * PAGE)
    for page in (0, 1, 2, 0):  # 1 é a menos recente
        m.access(1, page * PAGE)
    result = m.access(1, 3 * PAGE)
    assert result.eviction is not None and result.eviction.page == 1
    assert resident(m, 1) == {0: 4, 2: 6, 3: 5}
    m.check()


def test_lru_classic_reference_string() -> None:
    """Sequência clássica de livro-texto, 3 molduras: 12 page faults com LRU."""
    m = manager(frames=3)
    m.create(1, 8 * PAGE)
    refs = [7, 0, 1, 2, 0, 3, 0, 4, 2, 3, 0, 3, 2, 1, 2, 0, 1, 7, 0, 1]
    faults = [m.access(1, page * PAGE).fault for page in refs]
    assert sum(faults) == 12
    m.check()


def test_lru_is_deterministic_across_processes() -> None:
    outcomes = []
    for _ in range(2):
        m = manager(frames=2)
        m.create(1, 2 * PAGE)
        m.create(2, 2 * PAGE)
        m.access(1, 0)
        m.access(2, 0)
        result = m.access(1, PAGE)
        assert result.eviction is not None
        outcomes.append((result.eviction.pid, result.eviction.page))
    assert outcomes == [(1, 0), (1, 0)]


def test_lru_matches_a_reference_model_on_random_traces() -> None:
    for seed in range(30):
        rng = random.Random(seed)
        frames = rng.randint(1, 5)
        m = manager(frames=frames, swap=256)
        pages = rng.randint(1, 10)
        m.create(1, pages * PAGE)
        model: OrderedDict[int, None] = OrderedDict()  # menos recente primeiro
        for _ in range(80):
            page = rng.randrange(pages)
            result = m.access(1, page * PAGE, write=rng.random() < 0.4)
            expected_fault = page not in model
            assert result.fault is expected_fault, (seed, page)
            if expected_fault and len(model) == frames:
                victim, _ = model.popitem(last=False)
                assert result.eviction is not None and result.eviction.page == victim
            elif expected_fault:
                assert result.eviction is None
            model[page] = None
            model.move_to_end(page)
            m.check()
        assert set(resident(m, 1)) == set(model)


# --- Segunda Chance ---------------------------------------------------------------


def test_second_chance_spares_referenced_pages() -> None:
    m = manager(frames=3, policy=ReplacementPolicy.SECOND_CHANCE)
    m.create(1, 5 * PAGE)
    for page in (0, 1, 2):
        m.access(1, page * PAGE)
    # todas referenciadas: o ponteiro limpa os três bits e volta à moldura 4
    first = m.access(1, 3 * PAGE)
    assert first.eviction is not None and first.eviction.page == 0
    m.access(1, 1 * PAGE)  # página 1 ganha o bit de novo
    second = m.access(1, 4 * PAGE)
    # ponteiro na moldura 5 (página 1, referenciada): segunda chance; vítima é a 2
    assert second.eviction is not None and second.eviction.page == 2
    m.check()


def test_policy_can_be_switched_and_parsed() -> None:
    assert (
        ReplacementPolicy.parse(" Segunda Chance ") is ReplacementPolicy.SECOND_CHANCE
    )
    with pytest.raises(InvalidArgument, match="opções: lru, segunda-chance"):
        ReplacementPolicy.parse("fifo")
    m = manager()
    m.set_policy(ReplacementPolicy.SECOND_CHANCE)
    assert m.policy is ReplacementPolicy.SECOND_CHANCE


# --- item 8: página modificada vai para o swap ----------------------------------


def test_dirty_victim_is_saved_to_swap_before_removal() -> None:
    m = manager(frames=1)
    m.create(1, 2 * PAGE)
    m.access(1, 0, write=True)
    m.access(1, 0, write=True)  # versão 2
    result = m.access(1, PAGE)
    assert result.eviction is not None
    assert (result.eviction.page, result.eviction.saved_to_swap) == (0, True)
    assert m.swap_slots() == ((0, 1, 0, 2),)  # slot 0 guarda a versão 2
    back = m.access(1, 0)
    assert back.loaded_from_swap == 0
    assert m.space(1).pages[0].version == 2  # nada se perdeu
    m.check()


def test_clean_victims_are_not_rewritten() -> None:
    m = manager(frames=1)
    m.create(1, 2 * PAGE)
    m.access(1, 0, write=True)
    m.access(1, PAGE)  # page-out da 0
    m.access(1, 0)  # page-in, limpa
    result = m.access(1, PAGE)
    assert result.eviction is not None
    assert (result.eviction.saved_to_swap, result.eviction.swap_slot) == (False, 0)
    assert m.totals.page_outs == 1


def test_never_written_pages_are_discarded_and_come_back_zeroed() -> None:
    m = manager(frames=1)
    m.create(1, 2 * PAGE)
    m.access(1, 0)
    result = m.access(1, PAGE)
    assert result.eviction is not None and result.eviction.swap_slot is None
    assert m.access(1, 0).loaded_from_swap is None
    assert m.swap_usage() == (0, 64)


def test_full_swap_blocks_the_fault_without_changing_anything() -> None:
    m = manager(frames=1, swap=0)
    m.create(1, 2 * PAGE)
    m.access(1, 0, write=True)
    before = (m.space(1), m.frames(), m.totals, m.tick)
    with pytest.raises(SwapFull, match="nada foi alterado"):
        m.access(1, PAGE)
    assert (m.space(1), m.frames(), m.totals, m.tick) == before
    m.check()


def test_swap_events_are_published_in_order() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    m = PagingManager(
        paged_memory(PAGE, 1), publish=lambda kind, **data: events.append((kind, data))
    )
    m.create(1, 2 * PAGE)
    m.access(1, 0, write=True)
    m.access(1, PAGE)
    m.access(1, 0)
    kinds = [kind for kind, _ in events]
    assert kinds == [
        "space_created",
        "page_fault",
        "page_fault",
        "page_out",
        "page_evicted",
        "page_fault",
        "page_evicted",
        "page_in",
    ]
    page_out = events[3][1]
    assert (page_out["pid"], page_out["page"], page_out["slot"], page_out["size"]) == (
        1,
        0,
        0,
        PAGE,
    )


# --- item 9: consistência das tabelas --------------------------------------------


@pytest.mark.parametrize("policy", list(ReplacementPolicy))
def test_tables_stay_consistent_under_random_load(policy: ReplacementPolicy) -> None:
    for seed in range(25):
        rng = random.Random(seed)
        m = manager(frames=rng.randint(1, 4), swap=512, policy=policy)
        versions: dict[tuple[int, int], int] = {}
        for pid in (1, 2, 3):
            m.create(pid, rng.randint(1, 6 * PAGE))
        for _ in range(120):
            pid = rng.choice(m.pids())
            space = m.space(pid)
            page = rng.randrange(space.page_count)
            write = rng.random() < 0.5
            m.access(
                pid,
                page * PAGE + rng.randrange(min(PAGE, space.size - page * PAGE)),
                write=write,
            )
            if write:
                versions[(pid, page)] = versions.get((pid, page), 0) + 1
            m.check()
            if rng.random() < 0.03 and len(m.pids()) > 1:
                gone = m.destroy(rng.choice(m.pids())).pid
                versions = {k: v for k, v in versions.items() if k[0] != gone}
                m.check()
        for (pid, page), version in versions.items():
            assert (
                m.space(pid).pages[page].version == version
            )  # nenhuma escrita perdida


def test_destroy_releases_frames_and_swap() -> None:
    m = manager(frames=2)
    m.create(1, 3 * PAGE)
    m.create(2, PAGE)
    for page in range(3):
        m.access(1, page * PAGE, write=True)  # força um page-out
    assert m.swap_usage()[0] == 1
    info = m.destroy(1)
    assert info.resident == 2
    assert m.swap_usage() == (0, 64)
    assert all(frame.pid is None for frame in m.frames())
    m.access(2, 0)
    m.check()


def test_counters_are_kept_per_process_and_globally() -> None:
    m = manager(frames=1)
    m.create(1, PAGE)
    m.create(2, PAGE)
    m.access(1, 0, write=True)
    m.access(1, 0)
    m.access(2, 0)  # remove a página do processo 1 (modificada)
    one, two, total = m.space(1).counters, m.space(2).counters, m.totals
    assert (one.accesses, one.hits, one.faults, one.evictions, one.page_outs) == (
        2,
        1,
        1,
        1,
        1,
    )
    assert (two.accesses, two.faults, two.evictions) == (1, 1, 0)
    assert (total.accesses, total.faults, total.page_outs) == (3, 2, 1)
