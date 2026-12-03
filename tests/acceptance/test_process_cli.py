"""Etapa 5 pela CLI: processos e escalonamento."""

import io
from pathlib import Path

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


# --- mutex, carga aleatória e o cenário da etapa 5 -------------------------------

SCENARIO = Path(__file__).parent / "scenarios" / "etapa5_processos.txt"


def section(output: str, command: str, occurrence: int = 0) -> str:
    after = output.split(f"> {command}\n")[occurrence + 1]
    return after.split("\n> ", 1)[0]


def run_scenario() -> str:
    out = io.StringIO()
    assert main(["--script", str(SCENARIO)], out=out) == EXIT_OK, out.getvalue()
    return out.getvalue()


def test_process_scenario_covers_the_acceptance_items() -> None:
    output = run_scenario()
    first = section(output, "proc_run")
    # 1, 4 e 5: transições, Round-Robin e preempção por prioridade
    assert "P1 (editor) esgota o quantum (2 ms) e volta ao fim da fila 3" in first
    assert "é preemptado por P3 (alarme) (prioridade 1 < 3)" in first
    # 2 e 3: syscall bloqueia; o fim da E/S desbloqueia
    second = section(output, "proc_run", 1)
    assert "P4 (navegador) faz syscall de leitura (trilha 150)" in second
    assert "P4 (navegador) desbloqueia (E/S #" in second
    # 6: acessos à memória com PID, página, moldura e resultado
    assert "P4 acessa a página 0 (leitura): page fault → moldura 4" in second
    # 7: mutex com fila FIFO
    third = section(output, "proc_run", 2)
    assert "a posse passa a P7, o primeiro da fila" in third
    assert "a posse passa a P8, o primeiro da fila" in third
    assert "conta: livre; fila: vazia; aquisições: 3; disputas: 2" in output
    # 9: carga aleatória com semente
    assert "4 processos gerados com a semente 7" in output
    # deadlock detectado e explicado
    assert "P16 espera o mutex y, com P17, P17 espera o mutex x, com P16" in output
    # threads: dividem a memória e disputam o mutex do processo
    assert "a posse passa a T10 de P9, o primeiro da fila" in output
    assert "troca de contexto entre threads do mesmo processo" in output
    assert "threads: T10 é de P9, T11 é de P9" in output
    # 8: métricas
    metrics = section(output, "proc_metrics", 1)
    assert (
        "    3  alarme              3          5    2       0         0    2" in metrics
    )


def test_process_scenario_is_reproducible() -> None:
    assert run_scenario() == run_scenario()


def test_mutex_commands() -> None:
    code, text = run(
        "proc_mutex",
        "proc_sched --quantum 1",
        "proc_create a --burst 4 --lock 1:m --unlock 3:m",
        "proc_create b --burst 4 --lock 1:m --unlock 2:m",
        "proc_run --until 3",
        "proc_mutex",
        "!proc_create c --burst 4 --lock 1:m",
        "!proc_create c --burst 4 --lock x:m",
        "!proc_create c --burst 4 --unlock 1:m",
    )
    assert code == EXIT_OK, text
    assert "nenhum mutex usado ainda" in text
    assert "  m: lock depois de 1 ms de CPU" in text
    assert "m: dono P1; fila: P2; aquisições: 1; disputas: 1" in text
    assert "mutex não liberado antes do fim do burst: m" in text
    assert "inválido: 'x:m'; use MS:NOME" in text


def test_random_workload_is_reproducible_through_the_cli() -> None:
    outputs = [
        run("proc_random 5", "proc_run", "proc_timeline", options=("--seed", "11"))
        for _ in range(2)
    ]
    assert outputs[0] == outputs[1]
    assert outputs[0][0] == EXIT_OK
    other = run("proc_random 5", "proc_run", "proc_timeline", options=("--seed", "12"))
    assert other[1] != outputs[0][1]
    code, text = run("!proc_random 51", "!proc_random 0")
    assert code == EXIT_OK and "no máximo 50 processos" in text


def test_thread_commands() -> None:
    code, text = run(
        "proc_sched --quantum 1",
        'proc_create srv --burst 2 --memory 8KiB --refs "0"',
        'proc_thread 1 worker --burst 2 --refs "0 1w"',
        "proc_list",
        "proc_run",
        "proc_metrics",
        "!proc_thread 2 x --burst 1",
        "!proc_thread 1 x --burst 1",
    )
    assert code == EXIT_OK, text
    assert "thread criada: T2 (worker) no processo P1, burst 2 ms" in text
    assert (
        "    2  worker        normal      3  NOVO              0  0/2"
        "  (thread T2 de P1)" in text
    )
    assert "T2 de P1 acessa a página 0 (leitura): acerto, moldura 4" in text
    assert "trocas de contexto: 3 (3 entre threads do mesmo processo)" in text
    assert "por processo (somando as threads):" in text
    assert "T2 é uma thread do processo 1: informe o PID do processo" in text
    assert "o processo 1 já terminou" in text
