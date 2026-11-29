"""Etapa 5 pela CLI: processos e escalonamento."""

import io

from simulador_so.interfaces.cli.shell import EXIT_OK, main

WORKLOAD = (
    "proc_create A --burst 5",
    "proc_create B --burst 3 --arrival 1",
    "proc_create C --burst 2 --priority 1 --arrival 4",
)


def run(*commands: str, options: tuple[str, ...] = ()) -> tuple[int, str]:
    out = io.StringIO()
    argv = list(options)
    for command in commands:
        argv += ["-c", command]
    return main(argv, out=out), out.getvalue()


def test_run_prints_the_trace_in_time_order() -> None:
    code, text = run(*WORKLOAD, "proc_run")
    assert code == EXIT_OK, text
    lines = [line for line in text.splitlines() if line.startswith("t=")]
    times = [int(line[2:].split(":")[0]) for line in lines]
    assert times == sorted(times)
    assert "t=3: P1 (A) esgota o quantum (3 ms) e volta ao fim da fila 3" in text
    assert (
        "t=4: P2 (B) é preemptado por P3 (C) (prioridade 1 < 3) e volta ao fim da "
        "fila 3" in text
    )
    assert "simulação de 0 a 10 ms; todos os processos concluídos" in text


def test_timeline_and_metrics() -> None:
    code, text = run(*WORKLOAD, "proc_run", "proc_timeline", "proc_metrics")
    assert code == EXIT_OK, text
    assert "    P1 ###...##  " in text
    assert "    P2  ..#....##" in text
    assert "   CPU 1112331122" in text
    assert "    1  A                   0          8    8       3         0    5" in text
    assert "    2  B                   1         10    9       6         2    3" in text
    assert (
        "médias (processos concluídos): TAT 6,33 ms; espera 3 ms; resposta 0,67 ms"
        in text
    )
    assert "CPU: ocupada 10 de 10 ms observados (0 a 10 ms) → utilização 100%" in text
    assert (
        "despachos: 5; trocas de contexto: 4; preempções: 1; quantum esgotado: 1"
        in text
    )


def test_step_and_list_show_queues() -> None:
    code, text = run(*WORKLOAD, "proc_step", "proc_step", "proc_list")
    assert code == EXIT_OK, text
    assert "tick 1→2 ms" in text
    assert "    1  A             normal      3  EXECUTANDO        0  2/5" in text
    assert "    2  B             normal      3  PRONTO            1  0/3" in text
    assert "    3  C             normal      3" not in text
    assert "  fila 3: P2" in text and "executando: P1" in text


def test_scheduler_settings() -> None:
    code, text = run(
        "proc_sched --quantum 1 --preemption não",
        "proc_create A --burst 2",
        "proc_create B --burst 2",
        "proc_run",
        "proc_timeline",
        "!proc_sched --quantum 0",
        "!proc_sched --preemption talvez",
    )
    assert code == EXIT_OK, text
    assert "quantum de 1 ms; preempção por prioridade desligada" in text
    assert "   CPU 1212" in text


def test_quantum_program_option() -> None:
    code, text = run("proc_sched", options=("--quantum", "7"))
    assert code == EXIT_OK, text
    assert "quantum de 7 ms" in text


def test_invalid_process_arguments() -> None:
    code, text = run(
        "!proc_create x --burst 0",
        "!proc_create x --burst 2 --priority 9",
        "!proc_create x --burst 2 --kind outro",
        "!proc_create x",
        "proc_timeline",
        "proc_metrics",
    )
    assert code == EXIT_OK, text
    assert "prioridade fora da faixa 1 (mais alta) a 5 (mais baixa)" in text
    assert "tipo de processo desconhecido" in text
    assert "linha do tempo vazia" in text
    assert "nenhum processo" in text


# --- syscalls e memória -------------------------------------------------------------

INTEGRATED = (
    'proc_create editor --burst 6 --memory 12KiB --refs "0 1 2w 1" '
    "--syscall 2:read:120",
    "proc_create backup --burst 4 --priority 2 --arrival 1 --syscall 1:write:b40",
    "proc_create kernel-log --burst 2 --priority 1 --arrival 3 --kind critical "
    "--memory 2KiB",
)


def test_profile_is_shown_on_creation() -> None:
    code, text = run(*INTEGRATED)
    assert code == EXIT_OK, text
    assert "  memória: espaço paginado de 12 KiB (12288 B) (PID 1)" in text
    assert "  referências por ms de CPU, em ciclo: 0 1 2w 1" in text
    assert "  syscall depois de 2 ms de CPU: leitura (trilha 120)" in text
    assert "  syscall depois de 1 ms de CPU: gravação (bloco 40)" in text
    assert "  memória: segmento P3 de 2 KiB (2048 B) na região reservada" in text


def test_integrated_run_blocks_on_io_and_accesses_memory() -> None:
    code, text = run(*INTEGRATED, "proc_run", "proc_timeline", "proc_metrics")
    assert code == EXIT_OK, text
    for expected in (
        "t=0: P1 acessa a página 0 (leitura): page fault → moldura 4",
        "t=2: P2 (backup) faz syscall de gravação (bloco 40, na trilha 7) → "
        "requisição #1; BLOQUEADO",
        "t=2: disco: inicia a requisição #1 (trilha 7, deslocamento de 7 trilhas): "
        "conclusão em 4 ms",
        "t=3: P1 (editor) faz syscall de leitura (trilha 120) → requisição #2; "
        "BLOQUEADO",
        "t=4: P2 (backup) desbloqueia (E/S #1 concluída)",
        "t=11: P1 (editor) desbloqueia (E/S #2 concluída)",
        "t=12: P1 acessa a página 1 (leitura): acerto, moldura 5",
        "t=5: segmento P3 liberado",
        "t=15: espaço de endereçamento liberado (3 moldura(s))",
        "    P1 #.#bbbbbbbb####",
        "    1  editor              0         15   15       1         0    6"
        "          8        6       3",
    ):
        assert expected in text, expected


def test_invalid_profile_arguments() -> None:
    code, text = run(
        "!proc_create a --burst 3 --syscall 2:copy:5",
        "!proc_create a --burst 3 --syscall 2:read",
        "!proc_create a --burst 3 --syscall 5:read:1",
        "!proc_create a --burst 3 --refs x",
        "!proc_create a --burst 3 --refs 0",
        "proc_create a --burst 3 --syscall 1:leitura:B9 --syscall 2:w:7",
    )
    assert code == EXIT_OK, text
    assert "syscall inválida: '2:copy:5'" in text
    assert "deve ficar entre 1 e 2" in text
    assert "referências a páginas exigem --memory" in text
    assert "  syscall depois de 1 ms de CPU: leitura (bloco 9)" in text
    assert "  syscall depois de 2 ms de CPU: gravação (trilha 7)" in text
