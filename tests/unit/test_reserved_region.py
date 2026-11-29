"""Região reservada contígua (§7.2; §7.6, itens 1 a 3)."""

import random

import pytest

from simulador_so.config import FitStrategy, MemoryConfig
from simulador_so.domain.errors import (
    ConfigurationError,
    FixedSegment,
    InsufficientContiguousMemory,
    InvalidArgument,
    SegmentNotFound,
)
from simulador_so.domain.units import KIB
from simulador_so.memory.reserved import KERNEL_NAME, ReservedRegion

START, SIZE, KERNEL = 0, 16 * KIB, 4 * KIB


def region(fit: FitStrategy = FitStrategy.FIRST_FIT) -> ReservedRegion:
    return ReservedRegion(START, SIZE, KERNEL, fit)


def layout(r: ReservedRegion) -> list[tuple[str, int, int]]:
    return [(s.name, s.base, s.size) for s in r.segments]


def free(r: ReservedRegion) -> list[tuple[int, int]]:
    return [(i.start, i.size) for i in r.free_intervals()]


# --- item 1: processo crítico recebe intervalo contíguo -------------------------


def test_kernel_occupies_the_start_and_is_protected() -> None:
    r = region()
    kernel = r.segment(KERNEL_NAME)
    assert (kernel.base, kernel.size, kernel.fixed, kernel.protected) == (
        0,
        KERNEL,
        True,
        True,
    )
    with pytest.raises(FixedSegment):
        r.release(KERNEL_NAME)
    r.check()


def test_critical_process_gets_a_contiguous_interval() -> None:
    r = region()
    segment = r.allocate("escalonador", 3 * KIB)
    assert (segment.base, segment.end) == (KERNEL, KERNEL + 3 * KIB)
    assert free(r) == [(7 * KIB, 9 * KIB)]
    r.check()


# --- item 2: liberação cria lacunas; maior intervalo livre --------------------


def test_release_creates_holes_and_report_finds_the_largest() -> None:
    r = region()
    for name, size in (("a", 2 * KIB), ("b", 3 * KIB), ("c", 1 * KIB), ("d", 4 * KIB)):
        r.allocate(name, size)
    r.release("b")  # lacuna de 3 KiB
    r.release("d")  # lacuna de 4 KiB, que se junta ao 2 KiB final
    report = r.report()
    assert free(r) == [(6 * KIB, 3 * KIB), (10 * KIB, 6 * KIB)]
    assert (report.total_free, report.largest_free) == (9 * KIB, 6 * KIB)
    assert report.external_fragmentation == pytest.approx(3 / 9)
    r.check()


def test_request_fails_when_largest_hole_is_too_small_despite_total() -> None:
    r = region()
    for name in "abcdef":
        r.allocate(name, 2 * KIB)
    for name in "ace":
        r.release(name)
    assert r.report().total_free == 6 * KIB
    before = layout(r)
    with pytest.raises(InsufficientContiguousMemory) as error:
        r.allocate("grande", 3 * KIB)
    assert "maior intervalo livre tem 2 KiB" in error.value.message
    assert "fragmentação externa" in error.value.message
    assert layout(r) == before


def test_request_larger_than_total_free_says_so() -> None:
    with pytest.raises(InsufficientContiguousMemory, match="só há 12 KiB"):
        region().allocate("x", 13 * KIB)


# --- item 3: compactação --------------------------------------------------------


def test_compaction_removes_holes_without_overlap() -> None:
    r = region()
    for name, size in (("a", 2 * KIB), ("b", 3 * KIB), ("c", 1 * KIB), ("d", 2 * KIB)):
        r.allocate(name, size)
    r.release("a")
    r.release("c")
    moves = r.compact()
    assert [(m.name, m.old_base, m.new_base) for m in moves] == [
        ("b", 6 * KIB, 4 * KIB),
        ("d", 10 * KIB, 7 * KIB),
    ]
    assert layout(r) == [
        (KERNEL_NAME, 0, KERNEL),
        ("b", 4 * KIB, 3 * KIB),
        ("d", 7 * KIB, 2 * KIB),
    ]
    assert free(r) == [(9 * KIB, 7 * KIB)]
    r.check()


def test_compaction_keeps_fixed_segments_and_fills_earlier_gaps() -> None:
    r = region()
    r.allocate("tmp", 2 * KIB)
    r.allocate("fixo", 2 * KIB, fixed=True)  # em 6 KiB
    r.allocate("x", 3 * KIB)  # em 8 KiB
    r.allocate("y", 1 * KIB)  # em 11 KiB
    r.release("tmp")  # lacuna de 2 KiB antes do fixo
    moves = r.compact()
    fixo = r.segment("fixo")
    assert (fixo.base, fixo.size) == (6 * KIB, 2 * KIB)
    # x não cabe antes do fixo; y (1 KiB) cabe e vai para lá
    assert {m.name: (m.old_base, m.new_base) for m in moves} == {
        "y": (11 * KIB, 4 * KIB)
    }
    assert free(r) == [(5 * KIB, 1 * KIB), (11 * KIB, 5 * KIB)]
    r.check()


def test_compaction_on_a_compact_region_moves_nothing() -> None:
    r = region()
    r.allocate("a", 2 * KIB)
    assert r.compact() == ()


def test_segment_ids_survive_compaction() -> None:
    r = region()
    r.allocate("a", 1 * KIB)
    b = r.allocate("b", 1 * KIB)
    r.release("a")
    r.compact()
    moved = r.segment("b")
    assert moved.id == b.id and moved.base == KERNEL


# --- estratégias ------------------------------------------------------------------


def test_first_fit_and_best_fit_choose_different_holes() -> None:
    picks = {}
    for fit in FitStrategy:
        r = region(fit)
        for name, size in (
            ("a", 3 * KIB),
            ("b", 1 * KIB),
            ("c", 1 * KIB),
            ("d", 1 * KIB),
        ):
            r.allocate(name, size)
        r.release("a")  # lacuna de 3 KiB em 4 KiB
        r.release("c")  # lacuna de 1 KiB em 8 KiB
        picks[fit] = r.allocate("novo", 1 * KIB).base
    assert picks == {FitStrategy.FIRST_FIT: 4 * KIB, FitStrategy.BEST_FIT: 8 * KIB}


def test_best_fit_breaks_ties_by_lowest_address() -> None:
    r = region(FitStrategy.BEST_FIT)
    for name in "abcd":
        r.allocate(name, 1 * KIB)
    r.release("a")
    r.release("c")
    assert r.allocate("novo", 1 * KIB).base == 4 * KIB


@pytest.mark.parametrize("text", ["first-fit", "BEST_FIT", " best-fit "])
def test_fit_strategy_parsing(text: str) -> None:
    assert FitStrategy.parse(text) in set(FitStrategy)


def test_fit_strategy_rejects_unknown_names() -> None:
    with pytest.raises(InvalidArgument, match="opções: first-fit, best-fit"):
        FitStrategy.parse("worst-fit")


# --- validação --------------------------------------------------------------------


@pytest.mark.parametrize("name", ["", "a" * 33, "com\nquebra"])
def test_invalid_names_are_rejected(name: str) -> None:
    with pytest.raises(InvalidArgument, match="nome de segmento"):
        region().allocate(name, KIB)


def test_duplicate_names_and_bad_sizes_are_rejected() -> None:
    r = region()
    r.allocate("a", KIB)
    with pytest.raises(InvalidArgument, match="já existe"):
        r.allocate("a", KIB)
    with pytest.raises(InvalidArgument):
        r.allocate("b", 0)
    with pytest.raises(SegmentNotFound):
        r.release("inexistente")


# --- propriedades: comparação com um modelo de bytes ----------------------------


@pytest.mark.parametrize("seed", range(40))
@pytest.mark.parametrize("fit", list(FitStrategy))
def test_random_operations_keep_invariants(seed: int, fit: FitStrategy) -> None:
    """Modelo de referência: um mapa de ocupação com um byte por byte da região."""
    rng = random.Random(seed)
    r = region(fit)
    names: list[str] = []
    for step in range(60):
        action = rng.random()
        if action < 0.55:
            name, size = f"s{step}", rng.randint(1, 3 * KIB)
            free_before = r.report()
            try:
                segment = r.allocate(name, size, fixed=rng.random() < 0.2)
            except InsufficientContiguousMemory:
                assert free_before.largest_free < size
                continue
            assert free_before.largest_free >= size
            names.append(name)
            assert segment.size == size
        elif action < 0.85 and names:
            r.release(names.pop(rng.randrange(len(names))))
        else:
            before = {s.name: s for s in r.segments}
            moves = r.compact()
            after = {s.name: s for s in r.segments}
            assert before.keys() == after.keys()
            for name, segment in after.items():
                if segment.fixed:
                    assert segment.base == before[name].base
            assert {m.name for m in moves} == {
                n for n in after if after[n].base != before[n].base
            }
        occupied = bytearray(SIZE)  # 1 = byte pertence a algum segmento
        for segment in r.segments:
            assert occupied[segment.base : segment.end].count(0) == segment.size, (
                "sobreposição"
            )
            occupied[segment.base : segment.end] = b"\x01" * segment.size
        assert occupied.count(0) == r.report().total_free
        r.check()


# --- configuração do layout híbrido (§7.1) --------------------------------------


def test_default_layout_is_valid_and_frames_follow_physical_numbering() -> None:
    config = MemoryConfig()
    assert (config.reserved_end, config.frames_start, config.frames_end) == (
        16 * KIB,
        16 * KIB,
        32 * KIB,
    )
    assert config.first_frame == 4


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"reserved_size": 20 * KIB}, "se sobrepõem"),
        ({"frames_start": 18 * KIB}, "alinhado"),
        ({"frame_count": 5}, "ultrapassam o fim da RAM"),
        ({"reserved_start": 20 * KIB}, "ultrapassa o fim da RAM"),
        ({"kernel_size": 17 * KIB}, "não cabe"),
        ({"page_size": 3000}, "potência de 2"),
        ({"page_size": 128, "frames_start": 16 * KIB}, "a partir de 256"),
        ({"frame_count": 0}, "número de molduras"),
        ({"ram_size": 128 * 1024 * 1024}, "RAM acima"),
    ],
)
def test_invalid_layouts_are_rejected(kwargs: dict[str, int], message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        MemoryConfig(**kwargs)  # type: ignore[arg-type]


def test_regions_may_leave_unused_ram() -> None:
    config = MemoryConfig(ram_size=64 * KIB)
    assert (
        config.ram_size - config.reserved_size - config.frame_count * config.page_size
        == 32 * KIB
    )
