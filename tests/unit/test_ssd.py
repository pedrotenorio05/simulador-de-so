import random

import pytest

from simulador_so.domain.errors import InvalidArgument
from simulador_so.io.ssd import PageState, Ssd, WearPolicy


def hot_cold_workload(ssd: Ssd, *, rewrites: int = 400, seed: int = 1) -> None:
    """Preenche o SSD uma vez (dados frios) e regrava 3 páginas (dados quentes)."""
    rng = random.Random(seed)
    for lpn in range(ssd.logical_pages):
        ssd.write(lpn)
    for _ in range(rewrites):
        ssd.write(rng.choice([0, 1, 2]))


# --- mecânica da flash ------------------------------------------------------------


def test_capacity_keeps_one_block_of_spare_area() -> None:
    assert Ssd(blocks=8, pages_per_block=4).logical_pages == 28


def test_rewrite_goes_out_of_place_and_invalidates_the_old_page() -> None:
    ssd = Ssd(blocks=4, pages_per_block=4)
    first = ssd.write(0, b"v1")
    second = ssd.write(0, b"v2")
    assert (first.block, first.page) == (0, 0)
    assert (second.block, second.page) == (0, 1)
    assert second.previous == (0, 0)
    assert ssd.page_state(0, 0) is PageState.INVALID
    assert ssd.read(0).data == b"v2"


def test_unwritten_page_reads_as_empty() -> None:
    read = Ssd().read(5)
    assert (read.data, read.location) == (None, None)


def test_erase_happens_per_block_when_space_runs_out() -> None:
    ssd = Ssd(blocks=2, pages_per_block=4)  # 4 páginas lógicas, 8 físicas
    for lpn in range(4):
        ssd.write(lpn)
    for lpn in range(4):  # regrava tudo: enche o segundo bloco
        ssd.write(lpn)
    assert ssd.status().erases == 0
    result = ssd.write(0)  # não há página livre: coleta de lixo
    assert result.collection is not None
    assert result.collection.victim == 0  # bloco 0 só tem páginas inválidas
    assert result.collection.relocated == 0
    status = ssd.status()
    assert (status.erases, status.collections) == (1, 1)
    assert status.blocks[0].erase_count == 1
    assert ssd.check() == []


def test_garbage_collection_relocates_valid_pages_and_keeps_data() -> None:
    ssd = Ssd(blocks=3, pages_per_block=4)
    for lpn in range(8):
        ssd.write(lpn, f"dado {lpn}".encode())
    for _ in range(10):
        ssd.write(0, b"quente")
    assert ssd.status().collections > 0
    assert ssd.read(0).data == b"quente"
    assert all(ssd.read(lpn).data == f"dado {lpn}".encode() for lpn in range(1, 8))
    assert ssd.check() == []


def test_write_amplification_counts_relocations() -> None:
    ssd = Ssd(blocks=3, pages_per_block=4)
    hot_cold_workload(ssd, rewrites=50)
    status = ssd.status()
    assert status.flash_writes >= status.host_writes
    assert status.write_amplification == status.flash_writes / status.host_writes


# --- Teste de aceitação da etapa 2, item 8 ----------------------------------------


def test_item8_wear_counters_and_distribution_by_policy() -> None:
    plain, leveled = Ssd(policy=WearPolicy.NONE), Ssd(policy=WearPolicy.LEVELING)
    hot_cold_workload(plain)
    hot_cold_workload(leveled)
    a, b = plain.status(), leveled.status()

    # os contadores de desgaste foram atualizados
    assert a.erases == sum(block.erase_count for block in a.blocks) > 0
    assert b.erases == sum(block.erase_count for block in b.blocks) > 0
    # sem nivelamento, o desgaste se concentra; com ele, se distribui
    assert [block.erase_count for block in a.blocks] == [53, 0, 0, 0, 0, 0, 0, 70]
    assert a.wear_spread == 70
    assert b.wear_spread <= b.threshold
    assert b.max_erase < a.max_erase
    assert b.leveling_swaps > 0
    # ... ao custo de mais gravações internas
    assert b.write_amplification > a.write_amplification
    assert plain.check() == [] and leveled.check() == []


def test_leveling_is_deterministic() -> None:
    first, second = Ssd(policy=WearPolicy.LEVELING), Ssd(policy=WearPolicy.LEVELING)
    hot_cold_workload(first, seed=3)
    hot_cold_workload(second, seed=3)
    assert first.status() == second.status()


def test_life_used_is_relative_to_endurance() -> None:
    ssd = Ssd(blocks=2, pages_per_block=2, endurance=10)
    for _ in range(25):
        ssd.write(0)
    status = ssd.status()
    assert status.life_used == status.max_erase / 10


# --- propriedade -----------------------------------------------------------------


@pytest.mark.parametrize("policy", list(WearPolicy))
@pytest.mark.parametrize("seed", range(10))
def test_random_writes_never_lose_data(policy: WearPolicy, seed: int) -> None:
    rng = random.Random(seed)
    ssd = Ssd(blocks=5, pages_per_block=3, policy=policy, threshold=2)
    expected: dict[int, bytes] = {}
    for step in range(600):
        lpn = rng.randrange(ssd.logical_pages)
        if rng.random() < 0.7:
            data = f"{lpn}:{step}".encode()
            ssd.write(lpn, data)
            expected[lpn] = data
        else:
            assert ssd.read(lpn).data == expected.get(lpn)
    assert ssd.check() == []
    assert all(ssd.read(lpn).data == data for lpn, data in expected.items())


# --- validação --------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [{"blocks": 1}, {"pages_per_block": 0}, {"page_size": 0}, {"blocks": 2000}],
)
def test_invalid_geometry(kwargs: dict[str, int]) -> None:
    with pytest.raises(InvalidArgument):
        Ssd(**kwargs)  # type: ignore[arg-type]


def test_invalid_page_and_oversized_data() -> None:
    ssd = Ssd(page_size=4)
    with pytest.raises(InvalidArgument, match="fora do SSD"):
        ssd.write(ssd.logical_pages)
    with pytest.raises(InvalidArgument, match="não cabem"):
        ssd.write(0, b"12345")
    assert ssd.status().host_writes == 0


@pytest.mark.parametrize(
    ("text", "policy"),
    [("none", WearPolicy.NONE), ("leveling", WearPolicy.LEVELING)],
)
def test_policy_parsing(text: str, policy: WearPolicy) -> None:
    assert WearPolicy.parse(text) is policy
