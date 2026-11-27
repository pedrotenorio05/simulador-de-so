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
| 1 — Sistema de arquivos | árvore, caminhos, operações, alocação indexada e contígua, fragmentação e compactação | ✅ concluída |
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
python -m simulador_so --block-size 1KiB --blocks 64  # geometria do disco simulado
python -m simulador_so --allocation contigua        # estratégia de alocação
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
| `create <caminho> <tamanho>` | cria um arquivo sintético com o tamanho lógico informado (ex.: `10KiB`) e aloca seus blocos |
| `write_file <caminho> <texto>` | substitui o conteúdo de um arquivo **existente** (texto em UTF-8) e realoca seus blocos |
| `read_file <caminho>` | lê o arquivo a partir dos blocos: tamanho, blocos, fragmentação e conteúdo |
| `stat <caminho>` | metadados e blocos de um arquivo ou diretório, sem ler o conteúdo |
| `delete <caminho>` | remove um arquivo e libera seus blocos (diretórios exigem `rmdir`) |
| `tree [caminho]` | exibe a árvore em ordem alfabética, com tamanhos |
| `cd [caminho]` / `pwd` | muda / mostra o diretório de trabalho (o prompt também o exibe) |
| `fs_status [-d]` | ocupação do disco, fragmentação interna e externa e compactação; `-d` acrescenta o mapa de blocos, os proprietários e a alocação de cada arquivo |
| `fs_compact` | compacta o disco (alocação contígua): move os arquivos para o início e junta o espaço livre |
| `fs_format [--block-size T] [--blocks N] [--reserved R] [--allocation E]` | recria o FS vazio com outra geometria ou estratégia (**apaga tudo**) |

Exemplos completos:
[`etapa1_fs.txt`](tests/acceptance/scenarios/etapa1_fs.txt) (árvore e caminhos) e
[`etapa1_alocacao.txt`](tests/acceptance/scenarios/etapa1_alocacao.txt)
(alocação indexada, fragmentação interna e disco cheio) e
[`etapa1_contigua.txt`](tests/acceptance/scenarios/etapa1_contigua.txt)
(alocação contígua, fragmentação externa e compactação).

```text
simso:/> mkdir -p /sistema/logs
diretório criado: /sistema
diretório criado: /sistema/logs
simso:/> create /sistema/logs/app.log 10KiB
arquivo criado: /sistema/logs/app.log — 10 KiB (10240 B), conteúdo sintético
  blocos de dados: 2-4 (3 blocos)
  bloco de índice: 1 (overhead de metadados, não conta como dado)
  capacidade alocada a dados: 12 KiB (12288 B)
  bytes válidos no último bloco: 2 KiB (2048 B) de 4 KiB
  fragmentação interna: 2 KiB (2048 B) — 50% do último bloco, 16,7% do espaço alocado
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
| `NoSpace` | não há blocos livres suficientes (a mensagem mostra a conta) |
| `FragmentedSpace` | tipo de `NoSpace`: há blocos livres no total, mas nenhum trecho contíguo do tamanho pedido (só na alocação contígua) |
| `CompactionNotApplicable` | `fs_compact` com uma estratégia que não se beneficia de compactação |
| `FileTooLarge` | o tamanho excede o que um bloco de índice consegue endereçar |
| `AllocationConflict` | tentativa de dupla alocação ou dupla liberação de bloco |

### Disco simulado

O disco é uma sequência de blocos de tamanho fixo. Padrão: **1024 blocos de
4 KiB (4 MiB)**, configurável com `--block-size` e `--blocks` ou, dentro da
sessão, com `fs_format`. O tamanho de bloco é uma potência de 2 entre 512 B
e 64 KiB.

Cada bloco tem um papel:

| Símbolo no mapa | Papel | Conteúdo |
|---|---|---|
| `M` | metadado | blocos reservados no início do disco (padrão: 1) para superbloco, inodes e diretórios, representados de forma abstrata |
| `I` | índice | ponteiros de 4 bytes para os blocos de dados de um arquivo |
| `D` | dado | conteúdo do arquivo |
| `.` | livre | — |

Diretórios não ocupam blocos de dados: suas entradas fazem parte dos
metadados reservados.

### Alocação indexada

Cada arquivo não vazio tem um **bloco de índice**, que guarda, em ordem, um
ponteiro para cada bloco de dados. Os ponteiros ficam gravados *dentro* do
bloco de índice, e o inode guarda só o número desse bloco. Assim, o disco é a
fonte única tanto do conteúdo quanto do mapeamento.

- **Escolha de blocos:** sempre os livres de menor número (primeiro o
  índice, depois os dados). A política é determinística.
- **Gravação:** ao crescer, o arquivo mantém seus blocos e recebe novos; ao
  encolher, libera os do final. Arquivo vazio não ocupa bloco algum.
- **Tamanho máximo:** um bloco de índice tem `tamanho_bloco / 4` ponteiros,
  então o maior arquivo tem `(tamanho_bloco / 4) × tamanho_bloco` bytes
  (4 MiB com blocos de 4 KiB; 64 KiB com blocos de 512 B).
- **Espaço:** antes de alterar qualquer bloco, a estratégia confere se há
  blocos livres suficientes. Se não houver, a operação falha com `NoSpace` e
  o disco fica intacto — numa gravação, o conteúdo antigo é preservado.

### Alocação contígua

Escolhida com `--allocation contigua` ou `fs_format --allocation contigua`.
Cada arquivo ocupa um trecho de blocos consecutivos; o inode guarda o
primeiro bloco, e o tamanho lógico diz quantos seguem. Não há bloco de
índice.

- **Escolha de blocos (first-fit):** o primeiro trecho livre, a partir do
  início do disco, que tenha blocos suficientes.
- **Crescer:** se os blocos logo depois do arquivo estiverem livres, ele se
  estende no lugar; senão é realocado para o primeiro trecho que caiba
  (contando os próprios blocos como disponíveis), levando o conteúdo junto.
- **Encolher:** libera os blocos do final; o primeiro bloco não muda.

As duas estratégias implementam a interface `AllocationStrategy`, e o
serviço do FS não depende de nenhuma delas em particular. A alocação
encadeada não está implementada.

### Fragmentação

- `blocos_de_dados = ceil(tamanho_lógico / tamanho_bloco)`
- `fragmentação_interna = blocos_de_dados × tamanho_bloco − tamanho_lógico`

Exemplo: 10 KiB com blocos de 4 KiB ocupam 3 blocos de dados (12 KiB). A
fragmentação interna é de 2 KiB. Isso equivale a **50% do último bloco**, mas
a 16,7% do espaço alocado — o relatório mostra as duas proporções.

O bloco de índice **não** entra na capacidade de dados do arquivo; ele é
contado à parte, como overhead de metadados.

A fragmentação externa depende da estratégia:

- **Alocação indexada: não se aplica.** Os blocos de um arquivo não
  precisam ser contíguos, então blocos livres dispersos continuam
  utilizáveis. O relatório não inventa um valor e não recomenda compactação.
- **Alocação contígua: existe quando o espaço livre está dividido em vários
  trechos.** Há fragmentação externa quando o total livre basta para um
  pedido, mas nenhum trecho contíguo é grande o bastante — nesse caso a
  criação ou gravação falha com `FragmentedSpace`. O relatório mostra os
  blocos livres, em quantos trechos eles estão, o maior trecho e a fração do
  espaço livre fora dele.

### Compactação

`fs_compact` existe para a alocação contígua. Os arquivos são deslocados
para o início do disco, **na ordem em que já estão**, cada um logo depois
do anterior. O inode de cada arquivo movido passa a apontar para o novo
primeiro bloco, e o conteúdo vai junto. Ao final, todo o espaço livre fica
num único trecho.

- O plano de movimentação é calculado inteiro antes de mover o primeiro
  bloco. Como cada destino fica antes da origem (ou nela), mover bloco a
  bloco do início para o fim nunca sobrescreve um bloco ainda não movido.
- `fs_status` indica se a compactação é **necessária**, com a justificativa:
  na contígua, quando o espaço livre está em mais de um trecho; na indexada,
  nunca.
- Na indexada, `fs_compact` recusa com `CompactionNotApplicable`.

```text
simso:/> fs_compact
compactação concluída: 2 arquivos movidos, 4 blocos copiados
  /c: blocos 5-6 → 3-4
  /e: blocos 9-10 → 5-6
espaço livre antes: 5 blocos livres em 3 trechos (maior: 2)
espaço livre depois: 5 blocos livres em 1 trecho (maior: 5)
```

### Conteúdo dos arquivos

O conteúdo fica nos blocos de dados do disco simulado. Um arquivo pode estar
em um de dois modos, exibidos por `read_file` e `stat`:

- **sintético** — criado com `create`: os blocos são alocados e cada um
  registra quantos bytes são válidos, mas não há bytes reais. Serve para
  demonstrar alocação com arquivos grandes;
- **armazenado** — após `write_file`: os bytes são gravados nos blocos e o
  tamanho lógico passa a ser o tamanho do conteúdo.

### Garantias

- Toda operação resolve e valida o caminho, os nomes, o estado e o espaço em
  disco **antes** de alterar a árvore ou qualquer bloco; uma falha não deixa
  nada parcialmente criado, removido ou alocado.
- O disco recusa dupla alocação e dupla liberação de blocos.
- Excluir um arquivo libera todos os seus blocos, inclusive o de índice, e
  apaga o conteúdo deles.
- Cada criação, gravação, leitura e remoção publica um evento `fs/...` com o
  relógio lógico e os blocos envolvidos; `sim_status` mostra a contagem.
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
│   ├── models.py         # Directory, File (inode) e metadados
│   ├── path_resolver.py  # validação de nomes e resolução de caminhos
│   ├── block_device.py   # disco de blocos; recusa dupla alocação/liberação
│   ├── allocation.py     # AllocationStrategy, alocação indexada e contígua, compactação
│   ├── service.py        # FileSystemService: único ponto que altera árvore e disco
│   └── diagnostics.py    # invariantes e relatório de ocupação do disco
└── interfaces/cli/       # só tradução de texto e apresentação
    ├── commands.py       # tipos e registro de comandos
    ├── catalog.py        # reúne os comandos de todas as etapas
    ├── general_commands.py
    ├── fs_commands.py
    ├── fs_renderer.py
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
independente, que também conta os blocos livres de um disco pequeno (para
que falta de espaço seja frequente). Ele roda nas duas estratégias; na
contígua, inclui a compactação entre as operações sorteadas. A cada passo o teste confere se ambos
concordam sobre sucesso ou tipo de erro (inclusive `NoSpace`), sobre o
conteúdo da árvore e sobre os blocos livres; se árvore e disco continuam
íntegros (sem dupla alocação, sem bloco órfão, bytes válidos coerentes); e
se uma falha deixou árvore e disco intactos.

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
  - estratégias implementadas: indexada, com índice de nível único (sem
    blocos de indireção), e contígua (first-fit); a encadeada não existe;
  - a compactação move os blocos em memória, sem tempo de E/S e sem
    proteção contra queda de energia no meio da movimentação;
  - a estratégia vale para o disco inteiro: trocar de estratégia exige
    formatar;
  - os blocos reservados representam os metadados (superbloco, inodes,
    diretórios) de forma abstrata: diretórios não consomem blocos e a
    quantidade de arquivos não é limitada por uma tabela de inodes;
  - o disco não tem tempo de acesso nem geometria física: trilhas,
    escalonamento e latência pertencem à etapa de E/S;
  - não há links simbólicos ou físicos: cada nó tem um único pai;
  - não há renomear/mover, permissões nem proprietários (permissões chegam
    na etapa 3);
  - `rmdir` não tem modo recursivo; diretórios são esvaziados entrada a
    entrada;
  - `write_file` sobrescreve o conteúdo inteiro de um arquivo existente; não
    há escrita parcial nem acréscimo ao final;
  - `mkdir -p` não aceita `..` depois de um componente que ainda não existe
    (ex.: `mkdir -p /novo/../x`).
