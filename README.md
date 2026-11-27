# Simulador Didático de Sistema Operacional

Simulador, em Python, de conceitos de Sistemas Operacionais, organizado nas
cinco etapas da disciplina: sistema de arquivos, entrada/saída, segurança,
gerenciamento de memória e processos/concorrência.

> **Este projeto é um simulador em espaço de usuário, não um kernel real.**
> Disco, RAM, CPU, processos e dispositivos são abstrações implementadas em
> Python. Nenhum mecanismo simulado oferece segurança, persistência,
> criptografia ou tolerância a falhas equivalentes às de um sistema
> operacional ou hardware reais.

## Situação das etapas

| Etapa | Conteúdo | Situação |
|---|---|---|
| Fundação | estrutura do projeto, domínio comum, CLI, testes | ✅ concluída |
| 1 — Sistema de arquivos | árvore, caminhos, CRUD, alocação de blocos, fragmentação | 🚧 em desenvolvimento |
| 2 — Entrada/Saída | requisições de disco, FCFS/SSTF/SCAN, HDD/SSD, RAID | ⏳ planejada |
| 3 — Segurança | usuários, senhas, permissões rwx, criptografia, integridade | ⏳ planejada |
| 4 — Memória | região reservada, paginação, page fault, swap, LRU | ⏳ planejada |
| 5 — Processos | estados, escalonamento, syscalls, mutex, métricas | ⏳ planejada |

## Requisitos

- Python **3.11 ou superior**.
- O núcleo usa apenas a biblioteca padrão. `pytest` e `ruff` são
  dependências de desenvolvimento.

## Instalação

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Sem instalar, é possível executar a partir do diretório do projeto com
`PYTHONPATH=src python -m simulador_so`.

## Uso

O estado do simulador existe apenas em memória durante uma **sessão**. Por
isso os comandos são executados dentro de uma sessão, de uma destas formas:

```bash
python -m simulador_so                              # sessão interativa
python -m simulador_so --script cenario.txt         # comandos de um arquivo
python -m simulador_so -c sim_status -c help        # comandos avulsos, em uma sessão
python -m simulador_so --seed 7 --script cenario.txt
python -m simulador_so --help                       # opções e lista de comandos
```

Depois de instalado, o comando `simulador-so` equivale a
`python -m simulador_so`.

Dentro da sessão, `help` lista os comandos agrupados por etapa e
`help <comando>` (ou `<comando> -h`) mostra os argumentos de um deles.

### Comandos disponíveis

| Comando | Descrição |
|---|---|
| `help [comando]` | lista os comandos ou detalha um deles |
| `sim_status` | mostra semente, relógio lógico e eventos registrados |
| `exit` / `quit` | encerra a sessão |

Os comandos de cada etapa são acrescentados a esta tabela conforme forem
implementados.

### Formato de script

Scripts e cenários de demonstração seguem as regras abaixo:

- um comando por linha; linhas vazias e linhas iniciadas por `#` são
  ignoradas;
- cada comando é ecoado como `> comando`, para que a saída pareça uma sessão;
- a execução **para no primeiro erro inesperado** (código de saída `1`);
- uma linha iniciada por `!` declara que o comando **deve falhar**: o erro é
  exibido com a marca `(falha esperada)` e a execução continua. Se o comando
  tiver sucesso, o script é interrompido como falho. Isso permite demonstrar
  rejeições previstas, como criar um arquivo cujo diretório pai não existe.

Exemplo: [`tests/acceptance/scenarios/etapa0_fundacao.txt`](tests/acceptance/scenarios/etapa0_fundacao.txt).

Códigos de saída: `0` sucesso, `1` comando falhou, `2` erro de uso (opção
inválida, script inexistente).

## Convenções

- **Unidades binárias.** 1 KiB = 1024 bytes, 1 MiB = 1024 KiB. A entrada
  aceita `B`, `KiB`, `MiB` e `GiB` (ex.: `10KiB`, `4096`). Rótulos decimais
  como `KB` e `MB` são rejeitados, para não haver dúvida entre 1000 e 1024.
  Decimais são exibidos com vírgula (`1,5 KiB`).
- **Tempo lógico.** O tempo simulado é medido em milissegundos lógicos de um
  relógio próprio do simulador. Ele só avança quando a simulação o faz
  avançar: nada depende do relógio do sistema nem de `sleep()`.
- **Determinismo.** Toda aleatoriedade usa um único gerador semeado por
  `--seed` (padrão `42`). A mesma semente, com os mesmos comandos, produz
  sempre o mesmo resultado.
- **Falhas sem efeito colateral.** Operações validam argumentos e estado
  antes de alterar qualquer coisa; uma operação que falha não deixa o
  simulador parcialmente modificado.
- **Erros.** Falhas previstas são exceções derivadas de `SimulatorError` e
  aparecem como `erro: <mensagem>`. Qualquer outra exceção indica defeito do
  simulador e não é ocultada.

## Arquitetura

Monólito modular: um único programa, dividido em pacotes com
responsabilidades delimitadas.

```text
src/simulador_so/
├── __main__.py           # python -m simulador_so
├── app.py                # Simulator: contexto único e composição dos serviços
├── config.py             # configuração imutável e validada
├── domain/               # independente da interface
│   ├── errors.py         # hierarquia de exceções
│   ├── validation.py     # validações reutilizáveis de argumentos
│   ├── units.py          # unidades, conversão e formatação
│   ├── clock.py          # relógio lógico (SimulationClock)
│   └── events.py         # eventos de domínio e barramento (EventBus)
└── interfaces/cli/       # só tradução de texto e apresentação
    ├── commands.py       # tipos e registro de comandos
    ├── catalog.py        # reúne os comandos de todas as etapas
    ├── general_commands.py
    ├── parser.py         # argumentos do programa e linhas da sessão
    ├── renderer.py       # formatação da saída
    └── shell.py          # modos interativo e script; main()
```

Os pacotes de cada etapa (`filesystem/`, `io/`, `security/`, `memory/`,
`processes/`) são acrescentados quando a etapa começa.

As dependências seguem uma direção: a interface chama serviços, e serviços
operam sobre o domínio. O domínio não importa a CLI, e a CLI não contém
regra de negócio. Os serviços podem ser chamados diretamente, sem passar
pelo terminal, o que é como os testes os exercitam.

`Simulator` é a única fonte de verdade do estado simulado. Relógio e
gerador pseudoaleatório são injetáveis, para que os testes controlem tempo
e aleatoriedade.

## Testes e validação

```bash
python -m pytest              # suíte completa
ruff check .                  # lint
ruff format --check .         # formatação
python -m simulador_so --help # verificação rápida da CLI
```

A suíte é organizada em `tests/unit` (regras isoladas), `tests/integration`
(comunicação entre subsistemas, a partir da etapa 2) e `tests/acceptance`
(o programa executado de ponta a ponta, incluindo os cenários em
`tests/acceptance/scenarios/`).

## Limitações

Esta seção registra o que é abstraído ou simplificado e cresce a cada etapa.

- O estado não é persistido entre sessões. Persistência opcional em JSON,
  com versão de esquema, pode ser acrescentada no futuro; `pickle` não será
  usado para arquivos fornecidos por usuários.
- O histórico de eventos é mantido inteiro em memória: adequado a sessões
  didáticas, não a execuções longas.
- As mensagens internas do `argparse` foram traduzidas apenas nos casos
  mais comuns; mensagens raras podem aparecer em inglês.
