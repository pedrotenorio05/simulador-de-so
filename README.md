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
| 1 — Sistema de arquivos | árvore, caminhos e operações ✅; alocação de blocos e fragmentação 🚧 | 🚧 em desenvolvimento |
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

**Geral**

| Comando | Descrição |
|---|---|
| `help [comando]` | lista os comandos ou detalha um deles |
| `sim_status` | mostra semente, relógio lógico e eventos registrados |
| `exit` / `quit` | encerra a sessão |

**Etapa 1 — Sistema de arquivos**

| Comando | Descrição |
|---|---|
| `mkdir [-p] <caminho>` | cria um diretório; `-p` cria os ancestrais ausentes e não falha se já existir |
| `rmdir <caminho>` | remove um diretório **vazio** |
| `create <caminho> <tamanho>` | cria um arquivo sintético com o tamanho lógico informado (ex.: `10KiB`) |
| `write_file <caminho> <texto>` | substitui o conteúdo de um arquivo **existente** (texto em UTF-8) |
| `read_file <caminho>` | mostra tamanho e conteúdo de um arquivo |
| `delete <caminho>` | remove um arquivo (diretórios exigem `rmdir`) |
| `tree [caminho]` | exibe a árvore em ordem alfabética, com tamanhos |
| `cd [caminho]` / `pwd` | muda / mostra o diretório de trabalho (o prompt também o exibe) |
| `fs_status` | resume diretórios, arquivos, tamanho lógico e bytes armazenados |

Exemplo completo: [`tests/acceptance/scenarios/etapa1_fs.txt`](tests/acceptance/scenarios/etapa1_fs.txt).

```text
simso:/> mkdir -p /sistema/logs
diretório criado: /sistema
diretório criado: /sistema/logs
simso:/> create /sistema/logs/app.log 10KiB
arquivo criado: /sistema/logs/app.log — 10 KiB (10240 B), conteúdo sintético
simso:/> tree
/
└── sistema/
    └── logs/
        └── app.log (10 KiB)

2 diretórios, 1 arquivo
```

## Sistema de arquivos (etapa 1)

### Caminhos

- Caminhos absolutos começam em `/`; os demais são relativos ao diretório
  de trabalho da sessão.
- `.` é o próprio diretório e `..` o diretório pai. `..` na raiz continua
  na raiz, como em POSIX: a navegação nunca ultrapassa `/`.
- Barras repetidas são normalizadas (`/a//b` = `/a/b`). Uma barra final
  exige que o alvo seja um diretório.
- A resolução percorre a árvore real, componente a componente: atravessar
  um arquivo como se fosse diretório (`/a/arquivo/x`) é erro.
- Nomes: até 255 bytes em UTF-8, sem `/`, sem caracteres de controle e sem
  espaços nas pontas; `.` e `..` são reservados. Caminhos: até 4096 bytes.
- Nomes com espaço precisam de aspas na CLI: `create "/meus docs/a.txt" 1KiB`.

### Erros

Cada falha tem um tipo próprio, para que testes e relatórios distingam as
causas:

| Erro | Quando ocorre |
|---|---|
| `NotFound` | um componente do caminho não existe (a mensagem indica qual) |
| `AlreadyExists` | já há uma entrada com esse nome no diretório |
| `NotDirectory` | a operação precisa de um diretório e encontrou um arquivo |
| `IsDirectory` | a operação precisa de um arquivo e encontrou um diretório |
| `DirectoryNotEmpty` | `rmdir` em diretório com entradas |
| `DirectoryBusy` | `rmdir` da raiz, do diretório de trabalho ou de um ancestral dele |
| `InvalidPath` | caminho ou nome sintaticamente inválido |

### Conteúdo dos arquivos

Um arquivo tem **tamanho lógico** e pode estar em um de dois modos, exibidos
por `read_file`:

- **sintético** — criado com `create`: só o tamanho lógico é simulado, não
  há bytes em memória. Serve para demonstrar alocação com arquivos grandes;
- **armazenado** — após `write_file`: os bytes existem em memória e o
  tamanho lógico passa a ser o tamanho do conteúdo.

### Garantias

- Toda operação resolve e valida o caminho, os nomes e o estado **antes** de
  alterar a árvore; uma falha não deixa nada parcialmente criado ou removido.
- Cada criação, gravação, leitura e remoção publica um evento `fs/...` com o
  relógio lógico; `sim_status` mostra a contagem.
- Cada nó recebe um número de inode único, nunca reaproveitado.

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
├── session.py            # sessão do usuário: diretório de trabalho
├── domain/               # independente da interface
│   ├── errors.py         # hierarquia de exceções
│   ├── validation.py     # validações reutilizáveis de argumentos
│   ├── units.py          # unidades, conversão e formatação
│   ├── clock.py          # relógio lógico (SimulationClock)
│   └── events.py         # eventos de domínio e barramento (EventBus)
├── filesystem/           # etapa 1
│   ├── models.py         # Directory, File e metadados
│   ├── path_resolver.py  # validação de nomes e resolução de caminhos
│   ├── service.py        # FileSystemService: único ponto que altera a árvore
│   └── diagnostics.py    # verificação das invariantes da árvore
└── interfaces/cli/       # só tradução de texto e apresentação
    ├── commands.py       # tipos e registro de comandos
    ├── catalog.py        # reúne os comandos de todas as etapas
    ├── general_commands.py
    ├── fs_commands.py
    ├── parser.py         # argumentos do programa e linhas da sessão
    ├── renderer.py       # formatação da saída
    └── shell.py          # modos interativo e script; main()
```

Os pacotes das próximas etapas (`io/`, `security/`, `memory/`,
`processes/`) são acrescentados quando cada etapa começa.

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

O sistema de arquivos também tem um **teste de propriedade**
(`tests/unit/test_fs_properties.py`): sequências aleatórias de operações,
com sementes fixas, são aplicadas ao serviço e a um modelo de referência
independente. A cada passo o teste confere se ambos concordam sobre sucesso
ou tipo de erro e sobre o conteúdo da árvore, se a árvore continua íntegra e
se uma falha deixou o estado intacto.

## Limitações

Esta seção registra o que é abstraído ou simplificado e cresce a cada etapa.

- O estado não é persistido entre sessões. Persistência opcional em JSON,
  com versão de esquema, pode ser acrescentada no futuro; `pickle` não será
  usado para arquivos fornecidos por usuários.
- O histórico de eventos é mantido inteiro em memória: adequado a sessões
  didáticas, não a execuções longas.
- As mensagens internas do `argparse` foram traduzidas apenas nos casos
  mais comuns; mensagens raras podem aparecer em inglês.
- Sistema de arquivos:
  - arquivos ainda não ocupam blocos de disco simulado: há apenas a árvore
    lógica e o tamanho lógico de cada arquivo;
  - não há links simbólicos ou físicos: cada nó tem um único pai;
  - não há renomear/mover, permissões nem proprietários (permissões chegam
    na etapa 3);
  - `rmdir` não tem modo recursivo; diretórios são esvaziados entrada a
    entrada;
  - `write_file` sobrescreve o conteúdo inteiro de um arquivo existente; não
    há escrita parcial nem acréscimo ao final;
  - `mkdir -p` não aceita `..` depois de um componente que ainda não existe
    (ex.: `mkdir -p /novo/../x`).
