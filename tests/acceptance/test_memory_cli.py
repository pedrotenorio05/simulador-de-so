"""Etapa 4 pela CLI: região reservada."""

import io
from pathlib import Path

from simulador_so.app import build_simulator
from simulador_so.config import SimulatorConfig
from simulador_so.interfaces.cli.shell import EXIT_OK, main

FRAGMENTED = (
    "mem_reserve escalonador 2KiB --fixed",
    "mem_reserve driver 3KiB",
    "mem_reserve monitor 2KiB",
    "mem_reserve log 4KiB",
    "mem_release driver",
    "mem_release monitor",
)


def run(*commands: str) -> tuple[int, str]:
    out = io.StringIO()
    argv: list[str] = []
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def test_status_shows_the_hybrid_layout() -> None:
    code, text = run("mem_status")
    assert code == EXIT_OK, text
    assert "região reservada: 0x00000–0x03FFF, 16 KiB, contígua" in text
    assert (
        "região dinâmica:  0x04000–0x07FFF, 16 KiB: molduras 4 a 7 (4 × 4 KiB)" in text
    )
    assert "núcleo (#0): 0x00000–0x00FFF, 4 KiB (4096 B), fixo, protegido" in text


def test_fragmentation_blocks_a_request_until_compaction() -> None:
    code, text = run(
        *FRAGMENTED,
        "!mem_reserve backup 6KiB",
        "mem_compact",
        "mem_reserve backup 6KiB",
    )
    assert code == EXIT_OK, text
    assert (
        "o maior intervalo livre tem 5 KiB (5120 B); há 6 KiB (6144 B) livres" in text
    )
    assert "log (#4): 0x02C00 → 0x01800 (4 KiB (4096 B))" in text
    assert "backup (#5): 0x02800–0x03FFF, 6 KiB (6144 B), realocável" in text


def test_status_reports_external_fragmentation() -> None:
    code, text = run(*FRAGMENTED, "mem_status")
    assert code == EXIT_OK, text
    assert "livre: 6 KiB (6144 B) em 2 intervalos; maior intervalo livre: 5 KiB" in text
    assert "fragmentação externa: 16,7% do espaço livre fica fora do maior" in text


def test_best_fit_can_be_selected() -> None:
    code, text = run(
        "mem_reserve a 3KiB",
        "mem_reserve b 1KiB",
        "mem_reserve c 1KiB",
        "mem_reserve d 1KiB",
        "mem_release a",
        "mem_release c",
        "mem_fit best-fit",
        "mem_reserve novo 1KiB",
        "!mem_fit worst-fit",
    )
    assert code == EXIT_OK, text
    assert "segmento reservado (best-fit): novo (#5): 0x02000–0x023FF" in text


def test_kernel_cannot_be_released_and_names_are_checked() -> None:
    code, text = run("!mem_release núcleo", "!mem_release fantasma", "!mem_reserve x 0")
    assert code == EXIT_OK, text
    assert "'núcleo' é protegido" in text
    assert "segmento inexistente" in text


def test_reserved_region_publishes_events() -> None:
    simulator = build_simulator(SimulatorConfig())
    memory = simulator.memory
    memory.reserve("a", 1024)
    memory.reserve("b", 1024)
    memory.release("a")
    memory.compact()
    events = [
        (e.name, e.data) for e in simulator.events.history if e.source == "memory"
    ]
    assert [name for name, _ in events] == [
        "memory/segment_allocated",
        "memory/segment_allocated",
        "memory/segment_released",
        "memory/compacted",
    ]
    assert events[-1][1]["moves"] == ((2, 5 * 1024, 4 * 1024),)


# --- paginação ---------------------------------------------------------------------


def test_paging_through_the_cli() -> None:
    code, text = run(
        "mem_create 1 10KiB",
        "!mem_translate 1 5000",
        "mem_access 1 5000",
        "mem_translate 1 5000",
        "!mem_access 1 10240",
        "mem_table 1",
    )
    assert code == EXIT_OK, text
    assert "10 KiB (10240 B) → 3 páginas de 4 KiB (0 a 2)" in text
    assert "fragmentação interna: 2 KiB (2048 B) sem uso na última página" in text
    assert "page fault: a página 1 do processo 1 não está residente" in text
    assert "página = 5000 // 4096 = 1; deslocamento = 5000 % 4096 = 904" in text
    assert "endereço físico = 4 × 4096 + 904 = 17288 (0x04388)" in text
    assert "violação de proteção: o endereço lógico 10240 está fora" in text
    assert "       1        4  0  1           1     —       0" in text


def test_reference_string_shows_pid_page_frame_and_result() -> None:
    code, text = run("mem_create 1 20KiB", "mem_refs 1 0w 1 2 3 0 4 1w")
    assert code == EXIT_OK, text
    assert (
        "[t=1] PID 1, página 0, escrita: PAGE FAULT → moldura 4; moldura livre" in text
    )
    assert "[t=5] PID 1, página 0, leitura: acerto na moldura 4" in text
    assert (
        "[t=6] PID 1, página 4, leitura: PAGE FAULT → moldura 5; vítima: PID 1, "
        "página 1 (limpa e nunca gravada: descartada)" in text
    )
    assert "7 referências: acertos 1; page faults 6 (85,7%)" in text


def test_swap_round_trip_and_frames_view() -> None:
    code, text = run(
        "mem_create 1 20KiB",
        "mem_refs 1 0w 1 2 3 4 0",
        "mem_frames",
        "mem_stats",
    )
    assert code == EXIT_OK, text
    assert "vítima: PID 1, página 0 (modificada: gravada no swap, slot 0)" in text
    assert "carregada do swap, slot 0" in text
    assert "slot 0: PID 1, página 0 (versão 1)" in text
    assert "total: acessos 6; acertos 0; page faults 6 (100%); remoções 2; " in text
    assert "PID 1: 20 KiB (20480 B) em 5 páginas de 4 KiB → 0 B sem uso" in text
    assert "fragmentação externa: não se aplica às molduras" in text


def test_swap_generates_io_requests() -> None:
    """Memória → E/S (§9): page-out e page-in viram requisições de disco."""
    code, text = run("mem_create 1 20KiB", "mem_refs 1 0w 1 2 3 4 0", "io_schedule")
    assert code == EXIT_OK, text
    assert (
        "gravação na trilha 180 (memória: swap-out do processo 1, página 0, slot 0)"
        in text
    )
    assert (
        "leitura na trilha 180 (memória: swap-in do processo 1, página 0, slot 0)"
        in text
    )


def test_second_chance_policy_and_program_options() -> None:
    out = io.StringIO()
    code = main(
        [
            "--page-size",
            "1KiB",
            "--frames",
            "2",
            "-c",
            "mem_policy segunda-chance",
            "-c",
            "mem_create 7 3KiB",
            "-c",
            "mem_refs 7 0 1 2",
            "-c",
            "mem_status",
        ],
        out=out,
    )
    text = out.getvalue()
    assert code == EXIT_OK, text
    assert "3 KiB (3072 B) → 3 páginas de 1 KiB" in text
    assert "região paginada (segunda-chance): 2 de 2 molduras ocupadas" in text
    assert "molduras 16 a 17 (2 × 1 KiB)" in text


def test_invalid_arguments_are_reported() -> None:
    code, text = run(
        "!mem_access 1 0",
        "mem_create 1 4KiB",
        "!mem_create 1 4KiB",
        "!mem_access 1 -5",
        "!mem_refs 1 x",
        "!mem_policy fifo",
        "mem_access 1 0x10",
        "mem_access 1 1KiB",
    )
    assert code == EXIT_OK, text
    assert "não tem espaço de endereçamento (use mem_create)" in text
    assert "referência inválida: 'x'" in text
    assert "deslocamento = 16 % 4096 = 16" in text
    assert "deslocamento = 1024 % 4096 = 1024" in text


def test_paging_publishes_events_seen_by_the_io_service() -> None:
    simulator = build_simulator(SimulatorConfig())
    paging = simulator.memory.paging
    paging.create(1, 5 * 4096)
    for page in range(5):
        paging.access(1, page * 4096, write=True)
    pending = simulator.io.pending
    assert [(r.operation.value, r.track, r.size) for r in pending] == [
        ("gravação", 180, 4096)
    ]


# --- cenário da etapa 4: os 9 itens de §7.6 ------------------------------------

SCENARIO = Path(__file__).parent / "scenarios" / "etapa4_memoria.txt"


def section(output: str, command: str, occurrence: int = 0) -> str:
    after = output.split(f"> {command}\n")[occurrence + 1]
    return after.split("\n> ", 1)[0]


def test_memory_scenario_covers_the_acceptance_items() -> None:
    out = io.StringIO()
    assert main(["--script", str(SCENARIO)], out=out) == EXIT_OK, out.getvalue()
    output = out.getvalue()
    # 1. intervalo contíguo para o processo crítico
    assert "escalonador (#1): 0x01000–0x017FF, 2 KiB (2048 B), fixo" in output
    # 2. lacunas e maior intervalo livre
    status = section(output, "mem_status", 1)
    assert (
        "livre: 6 KiB (6144 B) em 2 intervalos; maior intervalo livre: 5 KiB" in status
    )
    assert "o maior intervalo livre tem 5 KiB (5120 B)" in output
    # 3. compactação sem mover o núcleo nem o fixo
    compact = section(output, "mem_compact")
    assert "log (#4): 0x02C00 → 0x01800" in compact
    assert "núcleo (#0): 0x00000–0x00FFF" in compact
    assert "escalonador (#1): 0x01000–0x017FF" in compact
    # 4. três páginas e 2 KiB de fragmentação interna
    assert "10 KiB (10240 B) → 3 páginas de 4 KiB" in output
    assert "fragmentação interna: 2 KiB (2048 B)" in output
    # 5. tradução
    assert "endereço físico = 4 × 4096 + 904 = 17288" in section(
        output, "mem_translate 1 5000"
    )
    # 6. page fault × violação de proteção
    assert "page fault: a página 2 do processo 1 não está residente" in output
    assert "violação de proteção: o endereço lógico 10240" in output
    # 7. LRU
    assert "vítima: PID 1, página 1 (limpa e nunca gravada" in section(
        output, "mem_refs 2 1"
    )
    # 8. página modificada salva no swap antes de sair
    refs = section(output, "mem_refs 1 1 2 0")
    assert "vítima: PID 1, página 0 (modificada: gravada no swap, slot 0)" in refs
    assert "carregada do swap, slot 0" in refs
    # 9. tabelas coerentes com as molduras
    frames = section(output, "mem_frames", 1)
    table = section(output, "mem_table 1")
    for page, frame in ((0, 7), (1, 5), (2, 6)):
        assert f"{frame:>7}  PID 1, página {page}" in frames
        assert f"  {page:>6}  {frame:>7}  " in table
    assert "       0        —  0  0           4     1       1" in section(
        output, "mem_table 2"
    )
    # Memória → E/S
    assert "swap-out do processo 1, página 0, slot 0" in section(output, "io_schedule")
    # 10. segmentação: base + deslocamento, limite, proteção e compactação
    assert "base 0x03000 + 100 = 0x03064 (limite 2048: ok)" in output
    assert "deslocamento 2048 ≥ limite 2048 do segmento 1 (dados)" in output
    assert "o segmento 0 (código) de controle é somente leitura" in output
    assert "controle:dados (#8): 0x03000 → 0x02C00" in output
    assert "base 0x02C00 + 100 = 0x02C64 (limite 2048: ok)" in output
    assert "t=2: tabela de segmentos de P3 liberada (2 segmentos)" in output


def test_memory_scenario_is_reproducible() -> None:
    outputs = []
    for _ in range(2):
        out = io.StringIO()
        main(["--script", str(SCENARIO)], out=out)
        outputs.append(out.getvalue())
    assert outputs[0] == outputs[1]
