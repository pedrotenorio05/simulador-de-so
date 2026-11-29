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
