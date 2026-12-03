"""Segmentação com base e limite na região reservada (etapa 4)."""

import random

import pytest

from invariants import check_simulator
from simulador_so.app import Simulator, build_simulator
from simulador_so.config import SimulatorConfig
from simulador_so.domain.errors import (
    InsufficientContiguousMemory,
    InvalidArgument,
    SegmentNotFound,
)
from simulador_so.domain.units import KIB
from simulador_so.interfaces.cli.memory_commands import parse_segment_specs
from simulador_so.memory.segmentation import SegmentationFault, SegmentSpec
from simulador_so.processes.models import ProcessKind

SPECS = (SegmentSpec("código", KIB, True), SegmentSpec("dados", 2 * KIB))


@pytest.fixture
def sim() -> Simulator:
    return build_simulator(SimulatorConfig())


def test_table_entries_are_contiguous_segments_in_the_reserved_region(
    sim: Simulator,
) -> None:
    table = sim.memory.segmentation.create("rt", SPECS)
    assert [(e.number, e.name, e.limit, e.read_only) for e in table] == [
        (0, "código", KIB, True),
        (1, "dados", 2 * KIB, False),
    ]
    names = [s.name for s in sim.memory.region.segments]
    assert names == ["núcleo", "rt:código", "rt:dados"]
    assert table[1].base == table[0].end  # first-fit, lado a lado


def test_translation_is_base_plus_offset(sim: Simulator) -> None:
    seg = sim.memory.segmentation
    [code, data] = seg.create("rt", SPECS)
    t = seg.translate("rt", "dados", 100)
    assert t.physical == data.base + 100
    assert seg.translate("rt", "0", KIB - 1).physical == code.base + KIB - 1


@pytest.mark.parametrize(
    ("segment", "offset", "write", "message"),
    [
        ("dados", 2 * KIB, False, "deslocamento 2048 ≥ limite 2048"),
        ("código", 5000, False, "limite 1024"),
        ("pilha", 0, False, "não tem o segmento 'pilha'"),
        ("7", 0, False, "0 a 1"),
        ("código", 0, True, "somente leitura"),
    ],
)
def test_violations_are_refused(
    sim: Simulator, segment: str, offset: int, write: bool, message: str
) -> None:
    sim.memory.segmentation.create("rt", SPECS)
    seen = []
    sim.events.subscribe(seen.append)
    with pytest.raises(SegmentationFault, match=message):
        sim.memory.segmentation.translate("rt", segment, offset, write=write)
    assert [e.name for e in seen] == ["memory/segmentation_fault"]


def test_compaction_moves_segments_and_translation_follows(sim: Simulator) -> None:
    memory = sim.memory
    memory.reserve("buraco", 3 * KIB)
    memory.segmentation.create("rt", SPECS)
    before = memory.segmentation.translate("rt", "dados", 10).physical
    memory.release("buraco")
    moves = memory.compact()
    assert {m.name for m in moves} == {"rt:código", "rt:dados"}
    after = memory.segmentation.translate("rt", "dados", 10).physical
    assert after == before - 3 * KIB  # mesma posição lógica, nova base


def test_creation_is_all_or_nothing(sim: Simulator) -> None:
    before = sim.memory.region.segments
    with pytest.raises(InsufficientContiguousMemory):
        sim.memory.segmentation.create(
            "rt", [SegmentSpec("a", 4 * KIB), SegmentSpec("b", 64 * KIB)]
        )
    assert sim.memory.region.segments == before
    assert sim.memory.segmentation.owners() == ()


@pytest.mark.parametrize(
    ("owner", "specs", "message"),
    [
        ("", SPECS, "dono inválido"),
        ("a:b", SPECS, "dono inválido"),
        ("rt", (), "de 1 a 8"),
        ("rt", (SegmentSpec("x", 1), SegmentSpec("x", 1)), "repetidos"),
        ("rt", (SegmentSpec("3", 1),), "nome de segmento inválido"),
        ("rt", (SegmentSpec("x", 0),), "tamanho"),
    ],
)
def test_invalid_tables_change_nothing(
    sim: Simulator, owner: str, specs: tuple[SegmentSpec, ...], message: str
) -> None:
    before = sim.memory.region.segments
    with pytest.raises(InvalidArgument, match=message):
        sim.memory.segmentation.create(owner, specs)
    assert sim.memory.region.segments == before


def test_table_segments_are_released_together(sim: Simulator) -> None:
    memory = sim.memory
    memory.segmentation.create("rt", SPECS)
    with pytest.raises(InvalidArgument, match="pertence à tabela"):
        memory.release("rt:dados")
    with pytest.raises(InvalidArgument, match="já tem uma tabela"):
        memory.segmentation.create("rt", SPECS)
    assert len(memory.segmentation.destroy("rt")) == 2
    assert [s.name for s in memory.region.segments] == ["núcleo"]
    with pytest.raises(SegmentNotFound):
        memory.segmentation.table("rt")


def test_critical_process_with_segments(sim: Simulator) -> None:
    info = sim.processes.create(
        "controle", 2, kind=ProcessKind.CRITICAL, segments=SPECS
    )
    assert info.memory == 3 * KIB and info.segment == "P1"
    assert [e.name for e in sim.memory.segmentation.table("P1")] == ["código", "dados"]
    check_simulator(sim)
    sim.processes.run()
    assert sim.memory.segmentation.owners() == ()
    assert "tabela de segmentos de P1 liberada (2 segmentos)" in [
        e.text for e in sim.processes.trace
    ]


def test_critical_process_with_memory_gets_a_one_segment_table(sim: Simulator) -> None:
    sim.processes.create("rt", 2, kind=ProcessKind.CRITICAL, memory=2 * KIB)
    [entry] = sim.memory.segmentation.table("P1")
    assert (entry.name, entry.region_name, entry.limit) == ("dados", "P1", 2 * KIB)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"segments": SPECS}, "só processos críticos"),
        (
            {"segments": SPECS, "kind": ProcessKind.CRITICAL, "memory": KIB},
            "não os dois",
        ),
    ],
)
def test_invalid_process_segments(
    sim: Simulator, kwargs: dict[str, object], message: str
) -> None:
    with pytest.raises(InvalidArgument, match=message):
        sim.processes.create("x", 2, **kwargs)  # type: ignore[arg-type]
    assert sim.memory.segmentation.owners() == ()


def test_pid_skips_an_owner_name_in_use(sim: Simulator) -> None:
    sim.memory.segmentation.create("P1", SPECS)
    assert sim.processes.create("a", 1).pid == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("código:1KiB:ro dados:2KiB", SPECS),
        ("a:512,b:1", (SegmentSpec("a", 512), SegmentSpec("b", 1))),
    ],
)
def test_parse_segment_specs(text: str, expected: tuple[SegmentSpec, ...]) -> None:
    assert parse_segment_specs(text) == expected


@pytest.mark.parametrize("text", ["", "a", "a:1:rw", "a:xyz"])
def test_parse_segment_specs_rejects(text: str) -> None:
    with pytest.raises(InvalidArgument):
        parse_segment_specs(text)


@pytest.mark.parametrize("seed", range(25))
def test_random_tables_keep_the_region_consistent(seed: int) -> None:
    rng = random.Random(seed)
    sim = build_simulator(SimulatorConfig())
    memory = sim.memory
    for step in range(30):
        owners = memory.segmentation.owners()
        action = rng.random()
        try:
            if action < 0.4:
                specs = [
                    SegmentSpec(f"s{i}", rng.randint(1, 3) * 512, rng.random() < 0.3)
                    for i in range(rng.randint(1, 3))
                ]
                memory.segmentation.create(f"o{step}", specs)
            elif action < 0.6 and owners:
                memory.segmentation.destroy(rng.choice(owners))
            elif action < 0.7:
                memory.compact()
            elif owners:
                owner = rng.choice(owners)
                table = memory.segmentation.table(owner)
                entry = rng.choice(table)
                offset = rng.randrange(entry.limit + 64)
                t = memory.segmentation.translate(owner, entry.name, offset)
                assert entry.base <= t.physical < entry.end
        except (InsufficientContiguousMemory, SegmentationFault):
            pass
        memory.region.check()
        memory.segmentation.check()
