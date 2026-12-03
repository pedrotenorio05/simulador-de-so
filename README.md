**Aluno: Pedro Henrique Tenório Costa  
Universidade: UFRPE  
Cadeira: Sistemas Operacionais   
Professor: Douglas Veras e Silva**

# Simulador de Sistema Operacional

Simulador, em Python, de conceitos de Sistemas Operacionais, organizado nas
cinco etapas da disciplina: (1) sistema de arquivos, (2) entrada/saída, (3) segurança,
(4) gerenciamento de memória e (5) processos/concorrência.

> **O projeto é um simulador em espaço de usuário e não um kernel real.**
> Disco, RAM, CPU, processos e dispositivos são abstrações implementadas em
> Python. Nenhum mecanismo simulado oferece segurança, persistência,
> criptografia ou tolerância a falhas equivalentes às de um sistema
> operacional ou hardware reais.

## Situação das etapas

| Etapa | Conteúdo | Situação |
|---|---|---|
| Fundação | estrutura do projeto, domínio comum, CLI, testes | ✅ concluída |
| 1 — Sistema de arquivos | árvore, caminhos, operações (inclusive `mv`), alocação indexada e contígua, fragmentação e compactação | ✅ concluída |
| 2 — Entrada/Saída | requisições de disco, escalonamento FCFS/SSTF/SCAN/C-SCAN, RAID 0/1/5 e SSD com wear leveling | ✅ concluída |
| 3 — Segurança | usuários, senhas, permissões rwx, ACL por usuário e grupo, criptografia AES-GCM, integridade e antivírus | ✅ concluída |
| 4 — Memória | modelo híbrido: região reservada com segmentação (base e limite) e paginação com page fault, swap, LRU e Segunda Chance | ✅ concluída |
| 5 — Processos | estados, threads, escalonamento por prioridade com Round-Robin, syscalls, mutex, métricas | ✅ concluída |
| Integração | fluxos entre etapas, invariantes globais e cenário completo | ✅ concluída |
| Versão web | o simulador no navegador (Pyodide), publicado pelo GitHub Actions | ✅ concluída |

A [figura da arquitetura](#arquitetura) mostra como as etapas se integram.

Para ver tudo funcionando de uma vez:

```bash
python -m simulador_so --script tests/acceptance/scenarios/integracao_completa.txt
```

## Versão web (sem instalar nada)

**Acesse: <https://pedrotenorio05.github.io/simulador-de-so/>**

A página roda o **mesmo código Python** deste repositório dentro do
navegador, com o [Pyodide](https://pyodide.org) (Python compilado para
WebAssembly). Não há servidor: o simulador executa no seu computador, e o
estado some ao fechar a aba.

- Um terminal igual ao da CLI: digite os comandos, use ↑/↓ para o histórico.
- Botões para rodar cada cenário de demonstração, num simulador novo; depois
  dele, a sessão continua a partir daquele estado.
- Diferenças: `login` e `passwd` exigem `--password` (não há leitura sem
  eco), e o PBKDF2 usa 60 mil iterações em vez de 600 mil, porque o
  WebAssembly é mais lento. O algoritmo é o mesmo.

Como é publicada: a cada push na `main`, o GitHub Actions
([`.github/workflows/site.yml`](.github/workflows/site.yml)) roda ruff, mypy e
pytest; se tudo passar, `web/build.py` monta o site (a página, o pacote em
`.zip` e os cenários) e o publica no GitHub Pages. Para ver localmente:

```bash
python web/build.py              # gera a pasta _site/
python -m http.server -d _site   # abra http://localhost:8000
```

## Requisitos

- Python **3.11 ou superior**.
- Uma única dependência: [`cryptography`](https://cryptography.io) (versão
  41 ou superior), usada para a criptografia AES-GCM da etapa 3. O restante
  usa só a biblioteca padrão. `pytest` e `ruff` são dependências de
  desenvolvimento.

## Instalação

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

Sem instalar o projeto, é possível executar a partir do diretório dele com
`PYTHONPATH=src python -m simulador_so`, desde que a `cryptography` esteja
instalada (`pip install cryptography`).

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
python -m simulador_so --page-size 1KiB --frames 3  # geometria da memória paginada
python -m simulador_so --quantum 2                  # quantum do Round-Robin, em ms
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
| `stat <caminho>` | metadados (inclusive permissões, dono e grupo) e blocos, sem ler o conteúdo |
| `delete <caminho>` | remove um arquivo e libera seus blocos (diretórios exigem `rmdir`) |
| `mv <origem> <destino>` | renomeia ou move um arquivo ou diretório; se o destino for um diretório existente, move para dentro dele. Só a entrada muda: inode, blocos e conteúdo continuam os mesmos |
| `tree [-l] [caminho]` | exibe a árvore em ordem alfabética, com tamanhos; `-l` mostra modo, dono e grupo |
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
root@simso:/> mkdir -p /sistema/logs
diretório criado: /sistema
diretório criado: /sistema/logs
root@simso:/> create /sistema/logs/app.log 10KiB
arquivo criado: /sistema/logs/app.log — 10 KiB (10240 B), conteúdo sintético
  blocos de dados: 2-4 (3 blocos)
  bloco de índice: 1 (overhead de metadados, não conta como dado)
  capacidade alocada a dados: 12 KiB (12288 B)
  bytes válidos no último bloco: 2 KiB (2048 B) de 4 KiB
  fragmentação interna: 2 KiB (2048 B) — 50% do último bloco, 16,7% do espaço alocado
root@simso:/> tree
/
└── sistema/
    └── logs/
        └── app.log (10 KiB)

2 diretórios, 1 arquivo
```

**Etapa 2 — Entrada/Saída**

| Comando | Descrição |
|---|---|
| `io_submit {read,write} <trilha...> [-b]` | enfileira requisições por trilha; com `-b`, as posições são blocos do FS |
| `io_schedule [-a ALGORITMO] [--head T] [--direction up\|down]` | atende a fila e mostra cada movimento; `--head`/`--direction` reposicionam a cabeça antes |
| `io_compare [--head T] [--direction up\|down]` | compara FCFS, SSTF, SCAN e C-SCAN na fila atual, **sem** atendê-la |
| `disk_status` | HDD, cabeça, mapeamento bloco → trilha, fila e total percorrido |
| `io_clear` | descarta a fila sem atendê-la |
| `raid_create {0,1,5} [--disks N] [--blocks B] [--block-size T]` | cria um arranjo RAID (padrão: 3 discos × 4 blocos de 16 B) |
| `raid_write <bloco> <texto>` / `raid_read <bloco>` | grava/lê um bloco lógico e mostra as operações físicas em cada membro |
| `raid_fail <disco>` / `raid_rebuild <disco>` | simula a falha de um membro / substitui e reconstrói o membro |
| `raid_status [-d]` | estado do arranjo, discos e mapa de faixas; `-d` mostra o conteúdo das unidades |
| `ssd_create [--blocks N] [--pages P] [--policy none\|leveling] ...` | cria um SSD simplificado |
| `ssd_write <página...> [--data T] [--repeat N]` / `ssd_read <página>` | grava/lê páginas lógicas |
| `ssd_workload [--hot K] [--rewrites N]` | carga de teste: dados frios gravados uma vez e K páginas quentes regravadas |
| `ssd_status` | desgaste por bloco, coletas de lixo e amplificação de escrita |

Exemplos completos: [`etapa2_io.txt`](tests/acceptance/scenarios/etapa2_io.txt)
(escalonamento) e
[`etapa2_armazenamento.txt`](tests/acceptance/scenarios/etapa2_armazenamento.txt)
(RAID e SSD).

**Etapa 3 — Segurança e proteção**

| Comando | Descrição |
|---|---|
| `login <usuário> [--password S]` | autentica; sem `--password`, a senha é pedida sem eco (só no modo interativo) |
| `logout` / `whoami` | encerra a sessão / mostra o usuário atual |
| `passwd [usuário] [--password S] [--current S]` | troca a própria senha (exige a atual) ou, se administrador, a de outro usuário |
| `user_add <nome> [--password S] [--admin] [--groups G1,G2] [--home]` | cria um usuário (exige administrador); `--home` cria `/home/<nome>` com modo 700 |
| `group_add <nome> [--members U1,U2]` | cria um grupo (exige administrador) |
| `user_list` | usuários, grupos e situação (administrador, sem senha, bloqueado) |
| `user_unlock <usuário>` | desbloqueia uma conta após falhas seguidas (exige administrador) |
| `chmod <modo> <caminho>` | altera as permissões, em octal (ex.: `750`); só o dono ou um administrador |
| `setfacl -m u:usuário:rwx\|g:grupo:rwx\|m::rwx <caminho>` | define uma entrada da ACL (usuário ou grupo nomeado) ou a máscara; só o dono ou um administrador |
| `setfacl -x u:usuário\|g:grupo <caminho>` / `setfacl -b <caminho>` | remove uma entrada / apaga a ACL inteira |
| `getfacl <caminho>` | mostra dono, grupo, entradas nomeadas, máscara e o efetivo de cada entrada |
| `chown <dono>[:grupo] <caminho>` | altera dono e/ou grupo (`:grupo` muda só o grupo); mudar o dono exige administrador, e o dono pode mudar o grupo para um grupo do qual faz parte |
| `audit_log [--last N]` | log de auditoria: logins, negações, alterações e alertas (exige administrador) |
| `encrypt_file <caminho>` / `decrypt_file <caminho>` | passa a guardar o arquivo cifrado com AES-256-GCM / volta a guardá-lo em claro (dono ou administrador) |
| `disk_inspect <bloco> [--bytes N]` | bytes brutos de um bloco, em hexadecimal, com o CRC32 (exige administrador) |
| `disk_search <texto>` | blocos em que um texto aparece **em claro** (exige administrador) |
| `disk_corrupt <bloco> [--offset N]` | simula corrupção acidental: inverte um bit sem atualizar o CRC32 (exige administrador) |
| `disk_tamper <bloco> [texto] [--offset N]` | simula adulteração: sobrescreve bytes e recalcula o CRC32; sem texto, inverte os bits de um byte (exige administrador) |
| `antivirus_scan` | verifica CRC32, hashes de referência e a assinatura de teste em todo o disco (exige administrador) |

Exemplo completo: [`etapa3_seguranca.txt`](tests/acceptance/scenarios/etapa3_seguranca.txt)
(usuários, matriz rwx, negações, criptografia e antivírus; cobre os itens
de aceitação da etapa).

**Etapa 4 — Memória**

| Comando | Descrição |
|---|---|
| `mem_status` | mapa da RAM (região reservada e molduras) e estado da região reservada |
| `mem_reserve <nome> <tamanho> [--fixed]` | reserva um intervalo contíguo na região reservada; `--fixed` impede que a compactação o mova |
| `mem_release <nome>` | libera um segmento (o núcleo não pode ser liberado) |
| `mem_compact` | compacta a região reservada, movendo só os segmentos realocáveis |
| `mem_fit <first-fit\|best-fit>` | escolhe como a região reservada procura um intervalo livre |
| `mem_seg_create <dono> <nome:tamanho[:ro]>...` | cria uma tabela de segmentos (base e limite) na região reservada; `ro` = somente leitura |
| `mem_seg_access <dono> <segmento> <deslocamento> [--write]` | traduz `(segmento, deslocamento)` para `base + deslocamento`, com checagem de limite e proteção |
| `mem_seg_table <dono>` / `mem_seg_free <dono>` | mostra / libera a tabela (processos: `P<pid>`) |
| `mem_create <pid> <tamanho>` | cria o espaço de endereçamento paginado de um processo (nenhuma página residente) |
| `mem_destroy <pid>` | libera as molduras e os slots de swap do processo |
| `mem_access <pid> <endereço> [--write]` | acessa um endereço lógico (`8200`, `0x2008` ou `8KiB`), tratando page faults |
| `mem_refs <pid> <página>...` | acessa uma sequência de páginas; `2w` é escrita na página 2 |
| `mem_translate <pid> <endereço>` | traduz sem acessar; falha com page fault se a página não estiver residente |
| `mem_table <pid>` | tabela de páginas: moldura, bits M e R, último uso, slot de swap e versão |
| `mem_frames` | molduras ocupadas e livres, e slots de swap em uso |
| `mem_policy <lru\|segunda-chance>` | política de substituição dos próximos page faults |
| `mem_stats` | acertos, page faults, remoções, page-outs e page-ins, por processo e no total, e fragmentação |

Exemplo completo: [`etapa4_memoria.txt`](tests/acceptance/scenarios/etapa4_memoria.txt)
(região reservada, tradução, page fault, LRU, swap, E/S e segmentação; cobre
os itens de aceitação da etapa).

**Etapa 5 — Processos e concorrência**

| Comando | Descrição |
|---|---|
| `proc_create <nome> --burst N [--priority P] [--arrival T] [--kind normal\|critical]` | cria um processo com N ms de CPU, chegando T ms depois de agora |
| `  … [--segments "código:1KiB:ro dados:2KiB"]` | só `critical`: tabela de segmentos com vários segmentos |
| `  … [--memory TAM] [--refs "0 1 2w"] [--syscall MS:read\|write:ALVO]…` | perfil: memória, páginas acessadas a cada ms de CPU (em ciclo) e E/S depois de MS ms de CPU, numa trilha (`120`) ou bloco (`b40`) |
| `proc_list` | processos, estados e filas de pronto |
| `proc_run [--ticks N \| --until T]` | avança a simulação e mostra os eventos; sem opção, até todos concluírem |
| `proc_step` | avança um tick (1 ms) |
| `proc_timeline` | linha do tempo (Gantt) por processo e da CPU |
| `proc_trace` | todos os eventos desde o início |
| `proc_metrics` | TAT, espera, resposta, CPU, utilização e trocas de contexto |
| `  … [--lock MS:NOME] [--unlock MS:NOME]…` | adquire ou libera um mutex depois de MS ms de CPU |
| `proc_thread <pid> <nome> --burst N [--refs "..."] [--syscall ...] [--lock MS:NOME] [--unlock MS:NOME]` | cria uma thread no processo `pid` (como `pthread_create`): herda prioridade, tipo e memória |
| `proc_mutex` | mutexes: dono, fila de espera, aquisições e disputas |
| `proc_random <N> [--seed S]` | cria N processos aleatórios (com memória, páginas e E/S), reproduzíveis pela semente |
| `proc_sched [--quantum N] [--preemption sim\|não]` | mostra ou ajusta o escalonador |

Exemplo completo: [`etapa5_processos.txt`](tests/acceptance/scenarios/etapa5_processos.txt)
(prioridade, Round-Robin, preempção, syscalls, memória, threads, mutex,
carga aleatória e um deadlock; cobre os itens de aceitação da etapa).

```text
root@simso:/> io_submit read 98 183 37 122 14
root@simso:/> io_schedule --algorithm sstf --head 53
escalonamento SSTF — cabeça inicial na trilha 53, sentido crescente
ordem: 53 → 37 → 14 → 98 → 122 → 183

   #  movimento  trilhas  requisição
   1  53 → 37         16  #3 leitura na trilha 37 (manual)
   2  37 → 14         23  #5 leitura na trilha 14 (manual)
   3  14 → 98         84  #1 leitura na trilha 98 (manual)
   4  98 → 122        24  #4 leitura na trilha 122 (manual)
   5  122 → 183       61  #2 leitura na trilha 183 (manual)

deslocamento total: 208 trilhas (média de 41,6 por requisição, 5 atendidas)
cabeça ao final: trilha 183, sentido crescente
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
| `DirectoryBusy` | `rmdir` da raiz, do diretório de trabalho ou de um ancestral dele; `mv` da raiz |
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
root@simso:/> fs_compact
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
- `mv` não copia dados: tira a entrada do diretório de origem e a põe no de
  destino. O inode, os blocos, a chave de cifra e a referência de
  integridade (que são indexados pelo inode) continuam válidos.
- Cada criação, gravação, leitura e remoção publica um evento `fs/...` com o
  relógio lógico e os blocos envolvidos; `sim_status` mostra a contagem.
- Cada nó recebe um número de inode único, nunca reaproveitado.

## Entrada/Saída (etapa 2)

### HDD simulado

O disco rígido tem **200 trilhas** (0 a 199), como nos exemplos clássicos, e
uma cabeça com posição e sentido. A cabeça começa na trilha 0, no sentido
crescente. O custo de um acesso é o **deslocamento da cabeça, em trilhas**;
não há modelo de rotação nem de tempo de transferência.

**Conversão bloco lógico → trilha.** Os blocos do sistema de arquivos são
distribuídos em ordem e por igual entre as trilhas:

    trilha = ⌊bloco × trilhas / total_de_blocos⌋

Com o disco padrão (1024 blocos), o bloco 512 fica na trilha 100. A conversão
acompanha a geometria atual: depois de um `fs_format`, ela muda junto.

### Requisições geradas pelo sistema de arquivos

O FS não conhece a E/S. O serviço de E/S **assina os eventos** do FS e
converte os blocos envolvidos em requisições, uma por bloco, de tamanho igual
ao bloco:

| Evento do FS | Requisições |
|---|---|
| criar arquivo (`create`) | gravação do bloco de índice (o conteúdo sintético não é gravado) |
| gravar (`write_file`) | gravação do bloco de índice e de todos os blocos de dados |
| ler (`read_file`) | leitura do bloco de índice e de todos os blocos de dados |
| compactar (`fs_compact`) | para cada bloco movido: leitura da origem e gravação do destino |
| formatar (`fs_format`) | descarta a fila, que se referia ao disco antigo |
| page-out da memória (etapa 4) | gravação do slot de swap, de tamanho igual à página |
| page-in da memória (etapa 4) | leitura do slot de swap |
| syscall de um processo (etapa 5) | leitura ou gravação da trilha ou do bloco pedido |

`mkdir`, `rmdir`, `delete` e `stat` só alteram ou leem metadados e não geram
E/S. Cada requisição registra número, operação, trilha, bloco, tamanho,
instante de chegada (relógio lógico) e origem — por exemplo,
`fs:/dados.bin (gravação)`.

As requisições se acumulam na fila e são atendidas em lote por
`io_schedule`, o que permite ver a ordem que cada algoritmo escolhe.

### Escalonadores

| Algoritmo | Regra |
|---|---|
| FCFS | ordem de chegada (instante e, depois, número da requisição) |
| SSTF | a mais próxima da cabeça; em empate, a de **menor trilha** e, depois, a que chegou antes |
| SCAN | atende tudo no sentido atual; se restarem requisições do outro lado, vai **até a borda** do disco e inverte |
| C-SCAN | atende só no sentido atual; se restarem requisições, vai até a borda, **volta à borda oposta** e continua no mesmo sentido |

Convenções que afetam o total:

- **SCAN:** a ida até a borda conta no deslocamento e aparece como movimento
  "até o limite". Se nada restar do outro lado, a cabeça para na última
  requisição atendida (não vai à borda sem motivo).
- **C-SCAN:** a ida até a borda **e** o retorno de borda a borda contam no
  total; o relatório mostra quanto de cada.
- Requisições na trilha onde a cabeça está são atendidas sem deslocamento.
- Requisições ao **mesmo bloco** ficam na mesma trilha e são atendidas na
  ordem de chegada, em qualquer algoritmo: uma leitura nunca passa à frente
  de uma gravação anterior no mesmo bloco.

Conferência com a fila clássica (cabeça em 53; 98, 183, 37, 122, 14, 124,
65, 67): FCFS 640, SSTF 236, SCAN rumo a 0 236 e C-SCAN crescente 382
trilhas (183 sem o retorno). Para a fila do guia (98, 183, 37, 122, 14),
o SSTF percorre 53 → 37 → 14 → 98 → 122 → 183, **208 trilhas**.

### RAID

`raid_create` monta um arranjo de discos simulados, independente do sistema
de arquivos (que continua sobre o disco de blocos). Cada membro é uma
sequência de blocos físicos; a linha *r* de todos os membros forma a
**faixa** (*stripe*) *r*. Os blocos são pequenos por padrão (16 B), para que
o conteúdo e a paridade apareçam em `raid_status -d`.

| Nível | Mapeamento do bloco lógico L | Capacidade | Tolera |
|---|---|---|---|
| RAID 0 | disco `L mod n`, faixa `L div n` | `n × blocos` | nenhuma falha |
| RAID 1 | faixa `L` em **todos** os discos | `blocos` | todas menos uma |
| RAID 5 | faixa `L div (n−1)`, posição `L mod (n−1)` entre os discos de dados | `(n−1) × blocos` | uma falha (exige ≥ 3 discos) |

**Paridade distribuída (RAID 5).** A paridade da faixa *s* fica no disco
`n − 1 − (s mod n)` e gira a cada faixa, para não concentrar as gravações
de paridade num só disco (o gargalo do RAID 4). Os dados ocupam os outros
discos em ordem crescente. Com 3 discos:

```text
faixa  disco 0   disco 1   disco 2
0      D0        D1        P
1      D2        P         D3
2      P         D4        D5
```

A paridade é o **XOR byte a byte** dos dados da faixa. Com um membro
perdido, qualquer unidade é o XOR das demais. Cada gravação ou leitura lista
as operações físicas que gerou:

- **gravação no RAID 5 (normal):** *read-modify-write* — lê dado e paridade
  antigos e grava `paridade ⊕ dado_antigo ⊕ dado_novo`: 4 operações por
  gravação lógica (a "penalidade de gravação pequena");
- **gravação degradada:** se o disco do dado falhou, só a paridade é
  regravada, calculada com os outros dados da faixa; se o disco da paridade
  falhou, só o dado é gravado;
- **leitura degradada:** XOR das unidades dos outros discos da faixa;
- **RAID 1:** a gravação atualiza todas as cópias ativas; a leitura usa a
  cópia ativa de menor número.

**Falhas.** `raid_fail` faz o membro perder todo o conteúdo. O estado do
arranjo passa a *degradado* enquanto a redundância cobre a perda e a
**falho** quando não cobre — no RAID 0 com uma falha, no RAID 5 com duas, no
RAID 1 quando todas as cópias se perdem. Num arranjo falho, toda leitura e
gravação é recusada explicitamente com `DataUnavailable`.

**Reconstrução.** `raid_rebuild` substitui o membro por um disco novo e o
refaz faixa a faixa (cópia de um espelho no RAID 1, XOR no RAID 5). O RAID 0
não pode ser reconstruído. Se outro membro falhar no meio da reconstrução, ela
é interrompida com `DataUnavailable` (há um teste para esse caso).

### SSD

`ssd_create` monta um SSD simplificado, sem cabeça nem trilhas. A flash é
dividida em **blocos de apagamento** com várias **páginas**:

- só se grava página **livre**, em ordem dentro do bloco; uma nova versão vai
  para outra página, e a antiga fica **inválida** (gravação fora do lugar);
- apagar é por **bloco inteiro**, e cada apagamento conta como um ciclo de
  vida do bloco — o desgaste é medido em apagamentos;
- um bloco fica de folga: a capacidade lógica é `(blocos − 1) × páginas`.

**Coleta de lixo.** Sem página livre, o bloco com mais páginas inválidas é
apagado e suas páginas válidas são regravadas nele.

**Políticas de desgaste** (`--policy`):

- `none` (**sem nivelamento**): grava no primeiro bloco com página livre;
- `leveling` (**com nivelamento**): *dinâmico* — grava no bloco livre menos
  apagado; *estático* — na coleta, se a vítima tem mais de `--threshold`
  apagamentos que o bloco menos apagado, os dois trocam de conteúdo: os
  dados frios vão descansar no bloco gasto e o bloco pouco usado passa a
  receber os dados quentes.

Com a mesma carga (`ssd_workload`: 28 páginas frias e 3 quentes regravadas
400 vezes), o bloco mais gasto cai de **57 para 18** apagamentos e a
diferença entre o mais e o menos gasto, de 57 para 6. O preço é mais
gravações internas: a amplificação de escrita (páginas gravadas na flash ÷
páginas pedidas) sobe de 1,13 para 1,28.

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

- senhas nunca são ecoadas: os valores de `--password` e `--current`
  aparecem como `****` (inclusive com `--password=valor` e entre aspas).
  Ainda assim, prefira o modo interativo para senhas reais: o arquivo de
  script continua contendo a senha em texto claro.

Exemplo: [`tests/acceptance/scenarios/etapa0_fundacao.txt`](tests/acceptance/scenarios/etapa0_fundacao.txt).

Códigos de saída: `0` sucesso, `1` comando falhou, `2` erro de uso (opção
inválida, script inexistente).

## Segurança (etapa 3)

> **Aviso:** a segurança deste simulador é **didática**. Ela demonstra
> conceitos dentro de um processo Python comum e não protege dados reais:
> quem executa o programa pode inspecionar a memória e o código.

### Usuários, grupos e sessão

- O simulador inicia com o usuário `root` (uid 0), **sem senha**, e a sessão
  já autenticada como ele, como no primeiro boot de um sistema. Defina uma
  senha com `passwd` antes de sair: uma conta sem senha não aceita login, e o
  `logout` avisa quando nenhuma conta administrativa poderia voltar.
- Cada usuário criado ganha um grupo privado com o mesmo nome e o mesmo
  número (uids a partir de 1000). Grupos criados com `group_add` começam no
  gid 2000. O grupo `admin` (gid 1) concede privilégio administrativo.
- Nomes de usuário e de grupo: letras minúsculas, dígitos, `_` e `-`,
  começando por letra ou `_`, até 32 caracteres.
- Depois de `logout`, a sessão fica sem usuário e **toda** operação no
  sistema de arquivos é recusada até um novo `login`.
- Os grupos de um usuário são lidos no login; mudanças de grupo valem a
  partir do login seguinte.

### Senhas e autenticação

- Senhas são guardadas apenas como hash **PBKDF2-HMAC-SHA256** com sal
  aleatório de 16 bytes (módulo `secrets`) e 600 mil iterações, a
  recomendação atual da OWASP. O número de iterações fica gravado com cada
  hash. A comparação usa `hmac.compare_digest` (tempo constante).
- Tamanho mínimo: 8 caracteres.
- Toda falha de login mostra a **mesma** mensagem (usuário inexistente,
  senha errada, conta sem senha ou bloqueada) e custa o mesmo tempo, para não
  revelar quais contas existem. O motivo real fica só na auditoria.
- Após **3 falhas seguidas**, a conta é bloqueada até um administrador usar
  `user_unlock`. Um login correto zera o contador.
- Uma falha de login não encerra a sessão atual.
- Senhas não aparecem em saídas, eventos, auditoria nem na representação
  textual dos objetos.

### Permissões

Cada arquivo e diretório tem dono, grupo e modo `rwx` em três classes.
Novos arquivos nascem com `644` (`-rw-r--r--`) e diretórios com `755`
(`drwxr-xr-x`), pertencentes a quem os criou.

A checagem acontece **dentro** do sistema de arquivos, em toda operação,
qualquer que seja a interface. Exatamente **uma** classe é consultada, na
ordem dono → grupo → outros: se você é o dono, valem só os bits do dono,
mesmo que os de "outros" sejam mais permissivos. Administradores (`root` e
membros de `admin`) têm acesso total.

| Operação | Permissão exigida |
|---|---|
| ler um arquivo (`read_file`) | `r` no arquivo |
| gravar (`write_file`) | `w` no arquivo |
| listar um diretório (`tree`) | `r` no diretório |
| atravessar um diretório (qualquer caminho que passe por ele, `cd`) | `x` em **cada** diretório do caminho |
| criar ou remover entradas (`create`, `mkdir`, `delete`, `rmdir`) | `w` e `x` no diretório pai |
| renomear ou mover (`mv`) | `w` e `x` no diretório de origem **e** no de destino |
| `chmod`, `setfacl`, `encrypt_file`, `decrypt_file` | ser o dono ou administrador |
| `disk_inspect`, `disk_search`, `disk_corrupt`, `disk_tamper`, `antivirus_scan` | administrador |
| `chown` mudando o dono, `fs_format`, `fs_compact`, `fs_status` | administrador |
| `chown :grupo` (só o grupo) | ser o dono e membro do grupo de destino, ou administrador |

No `tree`, um subdiretório que você pode atravessar mas não listar aparece
marcado com `[sem permissão para listar]`. As mensagens de negação dizem
qual permissão faltou, em qual caminho, qual classe foi aplicada e o modo
do nó, por exemplo:

```text
bob@simso:/> read_file /home/alice/notas.txt
erro: permissão negada: bob não tem permissão de execução (travessia) em
/home/alice (classe aplicada: outros; modo drwx------)
```

Caminhos alternativos (relativos, com `..`, `.` ou barras repetidas) passam
pela mesma resolução e pelas mesmas checagens.

### ACL (listas de controle de acesso)

Os bits rwx só distinguem três classes. Para dar acesso a **uma pessoa**
específica sem mudar o grupo do arquivo, existe a ACL, no modelo POSIX.1e
(o do `setfacl`/`getfacl` do Linux):

- **usuário nomeado** (`u:carol:r--`) e **grupo nomeado** (`g:auditoria:r-x`):
  entradas extras, além do dono, do grupo dono e de outros;
- **máscara** (`m::r--`): o máximo que qualquer entrada da classe de grupo
  (usuários nomeados, grupo dono e grupos nomeados) pode conceder. Ela é
  recalculada como a união dessas entradas a cada `setfacl -m`, como no
  Linux, e pode ser restringida depois com `m::`.

Com ACL, a decisão consulta, em ordem: dono (a máscara não se aplica) →
usuário nomeado → grupos (o dono e os nomeados de que a pessoa faz parte;
basta um conceder, e se algum casou mas nenhum concede, **não** cai em
"outros") → outros. Um nó com ACL aparece com `+` no modo (`-rw-r-----+`),
e a mensagem de negação mostra a classe e a máscara:

```text
alice@simso:/> setfacl -m u:carol:rw- /projetos/plano.txt
alice@simso:/> setfacl -m m::r-- /projetos/plano.txt
alice@simso:/> getfacl /projetos/plano.txt
# arquivo: /projetos/plano.txt
# dono: alice
# grupo: dev
user::rw-
user:carol:rw-          #efetivo: r--
group::r--
mask::r--
other::---
carol@simso:/> write_file /projetos/plano.txt "x"
erro: permissão negada: carol não tem permissão de escrita em /projetos/plano.txt
(classe aplicada: usuário nomeado (ACL); modo -rw-r-----+; máscara r--)
```

A ACL acompanha o nó num `mv` e some com ele no `delete`. Diferente do
Linux, `chmod` continua alterando os bits do grupo dono e não a máscara, que
é guardada à parte.

### Modo núcleo

Serviços internos (como o antivírus) precisam ler blocos de
qualquer arquivo. Para isso existe o **modo núcleo**, uma elevação
temporária que só o código do simulador pode pedir: não há comando, opção
ou usuário que a ative pela CLI. Cada elevação é registrada na auditoria com
o usuário que a originou e o motivo.

### Criptografia em repouso

`encrypt_file` passa a guardar um arquivo cifrado com **AES-256-GCM**, uma
cifra autenticada, implementada pela biblioteca `cryptography`. O simulador
não inventa algoritmo próprio.

- Cada arquivo cifrado tem a própria chave de 256 bits, gerada pelo sistema
  operacional real. As chaves ficam num **cofre do núcleo, fora do disco
  simulado**: os blocos guardam só `nonce ‖ ciphertext ‖ etiqueta`. Guardar a
  chave junto ao ciphertext anularia a proteção.
- A cifragem acontece **antes** de os bytes chegarem aos blocos: nem por um
  instante o texto em claro de um arquivo cifrado é gravado no disco.
  `disk_search` mostra isso.
- Cada gravação usa um **nonce novo** de 96 bits; o cofre recusa repetir um
  nonce com a mesma chave. Por isso gravar o mesmo texto duas vezes produz
  ciphertexts diferentes.
- O número do inode entra como dado associado (AAD): o ciphertext de um
  arquivo, copiado para outro, não é aceito.
- Chave errada ou qualquer bit alterado faz a leitura falhar com
  `falha na decifragem` (a etiqueta de 128 bits não confere), sem devolver
  dados parciais. Um arquivo vazio também é autenticado.
- O arquivo cifrado ocupa 28 B a mais no disco (12 de nonce e 16 de
  etiqueta). `stat`, `read_file` e `fs_status -d` mostram o tamanho em claro e
  o gravado; `tree` marca o arquivo com `[cifrado]`.
- Apagar um arquivo descarta a chave (*crypto-shredding*), e formatar o
  disco descarta todas.
- As permissões continuam valendo: a criptografia protege contra quem lê o
  disco por fora do sistema de arquivos, não substitui o `rwx`.

### Integridade e antivírus

O `antivirus_scan` roda em modo núcleo e separa três situações:

| Alerta | Como é detectado | Ação recomendada |
|---|---|---|
| corrupção acidental | o **CRC32** gravado com o bloco não confere com os bytes | restaurar de um backup; se repetir, trocar o disco |
| divergência do hash de referência | o **SHA-256** do bloco difere do registrado na última gravação legítima, embora o CRC confira | isolar o arquivo, investigar e restaurar de um backup confiável |
| assinatura de amostra (teste) | o conteúdo, decifrado se preciso, contém `SIMSO-TESTE-ASSINATURA-INOFENSIVA` | quarentena e remoção |

Cada alerta informa o arquivo, os blocos e a ação recomendada, e vai para a
auditoria.

- O **CRC32** é calculado pelo próprio disco a cada gravação. Ele pega erros
  da mídia, mas quem altera um bloco de propósito pode recalculá-lo
  (`disk_tamper` faz isso). A leitura de um bloco com CRC inválido é
  recusada.
- O **hash de referência** fica com um monitor do núcleo, que o atualiza
  apenas ao observar gravações feitas pelo sistema de arquivos, já
  autorizadas pelas permissões. Nenhum comando o altera diretamente.
  Assim, um usuário sem privilégio não consegue trocar o conteúdo e o hash
  ao mesmo tempo. Uma alteração por fora, como a de `disk_tamper`, não
  atualiza a referência, e por isso é detectada.
- Num arquivo em claro, a adulteração **passa despercebida na leitura**: o
  conteúdo falso é lido sem erro, e só a varredura o denuncia. Num arquivo
  cifrado, a própria leitura falha.
- A assinatura é uma string de laboratório inofensiva, no espírito do
  arquivo de teste EICAR. Não é código executável.
- Compactação e realocação movem um bloco corrompido **com** o CRC original:
  mover dados não "conserta" uma corrupção.

### Auditoria

O `audit_log` registra, com horário lógico: logins (permitidos e negados, com
o motivo real), logouts, bloqueios de conta (como alerta), criação de
usuários e grupos, trocas de senha, `chmod`/`chown`, negações de acesso no
sistema de arquivos, elevações ao modo núcleo, cifragens, inspeções e
alterações simuladas de blocos, varreduras e cada alerta do antivírus. Só administradores podem
consultá-lo.

## Memória (etapa 4)

### Modelo híbrido

A RAM simulada tem duas regiões, que não se sobrepõem:

- **região reservada**, contígua, para o núcleo e processos críticos;
- **região dinâmica**, com molduras de tamanho fixo para as páginas dos
  processos comuns.

O padrão é uma RAM pequena de propósito, para os efeitos aparecerem logo:

```text
RAM: 32 KiB (32768 B)
  região reservada: 0x00000–0x03FFF, 16 KiB, contígua
  região dinâmica:  0x04000–0x07FFF, 16 KiB: molduras 4 a 7 (4 × 4 KiB)
```

As molduras são numeradas pela posição física: a moldura `n` começa no
endereço `n × tamanho da página`. Por isso a primeira moldura dinâmica, em
16 KiB, é a de número 4. A configuração (`MemoryConfig`) define o tamanho
da RAM, o início e o tamanho da região reservada, o tamanho do núcleo, o
tamanho de página, o início e a quantidade de molduras. Ela recusa regiões
que se sobreponham ou ultrapassem a RAM, molduras desalinhadas e páginas
que não sejam potência de 2.

### Região reservada

O núcleo ocupa o início da região (4 KiB no padrão) e é **fixo e
protegido**: não sai do lugar e não pode ser liberado. Os demais segmentos
são reservados com `mem_reserve`, por nome, e são **realocáveis**, a menos
que se peça `--fixed`.

- **first-fit** (padrão): usa o primeiro intervalo livre, em ordem de
  endereço, que caiba.
- **best-fit**: usa o menor intervalo livre que caiba; empates vão para o de
  menor endereço.

Um pedido falha quando o **maior** intervalo livre é menor que ele, mesmo
que a soma dos livres bastasse. Essa é a **fragmentação externa**, que o
`mem_status` mede como a fração do espaço livre fora do maior intervalo:

```text
root@simso:/> mem_reserve backup 6KiB
erro: não há 6 KiB (6144 B) contíguos na região reservada: o maior intervalo
livre tem 5 KiB (5120 B); há 6 KiB (6144 B) livres no total, mas espalhados
(fragmentação externa; mem_compact os junta)
```

Na **compactação**, os segmentos fixos ficam onde estão e dividem a região
em lacunas. Os realocáveis, em ordem de endereço, vão um a um para a
primeira lacuna em que caibam. Um segmento pequeno pode, assim, ocupar um
buraco antes de um segmento fixo. Os segmentos são identificados pelo
número (`#id`), não pelo endereço: a compactação só muda a base, e cada
movimento é listado e publicado no evento `memory/compacted`.

### Segmentação (processos críticos)

Processos críticos não são paginados: cada parte lógica deles (código,
dados, pilha) é um **segmento** contíguo na região reservada, descrito por
uma linha da **tabela de segmentos** do dono, com **base**, **limite** e
**proteção**. O endereço lógico é o par `(segmento, deslocamento)`:

```text
físico = base + deslocamento      se 0 ≤ deslocamento < limite
violação de segmento               se deslocamento ≥ limite ou o segmento não existe
violação de proteção               se for escrita num segmento somente leitura (ro)
```

```text
root@simso:/> mem_seg_create controle código:1KiB:ro dados:2KiB pilha:1KiB
tabela de segmentos de controle:
   nº  nome          base     limite  proteção  físico
    0  código        0x02C00    1024  r-        0x02C00–0x02FFF
    1  dados         0x03000    2048  rw        0x03000–0x037FF
    2  pilha         0x03800    1024  rw        0x03800–0x03BFF
root@simso:/> mem_seg_access controle dados 100
controle: (1 dados, 100) [leitura] → base 0x03000 + 100 = 0x03064 (limite 2048: ok)
root@simso:/> mem_seg_access controle dados 2048
erro: violação de segmento: deslocamento 2048 ≥ limite 2048 do segmento 1 (dados)
de controle; acesso recusado
```

- A tabela guarda o **id** do segmento da região, não o endereço. A base é
  lida na hora da tradução, então a **compactação** move os segmentos e a
  tradução continua certa: é o papel do registrador de base.
- A tabela é criada e liberada **inteira** (tudo ou nada): se um segmento não
  couber, nenhum fica reservado; `mem_release` recusa um segmento que
  pertence a uma tabela.
- Um processo `critical` recebe a tabela `P<pid>`: com `--memory`, um
  segmento `dados`; com `--segments "código:1KiB:ro dados:2KiB"`, um por
  item. Ela é liberada quando o processo (a última thread) conclui.
- Cada violação publica o evento `memory/segmentation_fault`.

Paginação × segmentação, no simulador: a paginação usa blocos de tamanho fixo
(sem fragmentação externa, mas com interna na última página); a segmentação
usa blocos do tamanho exato de cada parte (sem fragmentação interna, mas com
externa, que a compactação resolve).

### Paginação e tradução

Cada processo comum recebe, com `mem_create`, um espaço de endereçamento
lógico dividido em páginas do tamanho das molduras. Um processo de 10 KiB,
com páginas de 4 KiB, ocupa 3 páginas e deixa 2 KiB sem uso na última: é a
**fragmentação interna**. Nenhuma página é carregada na criação; cada uma
entra na RAM no primeiro acesso (**paginação sob demanda**).

```text
página = endereço lógico // tamanho da página
deslocamento = endereço lógico % tamanho da página
endereço físico = número da moldura × tamanho da página + deslocamento
```

```text
root@simso:/> mem_translate 1 5000
processo 1, endereço lógico 5000 (0x01388):
  página = 5000 // 4096 = 1; deslocamento = 5000 % 4096 = 904
  página 1 → moldura 4
  endereço físico = 4 × 4096 + 904 = 17288 (0x04388)
```

Dois erros diferentes:

- endereço **fora do espaço** do processo: **violação de proteção**, e o
  acesso não acontece;
- endereço válido de página **não residente**: **page fault**. O
  `mem_access` trata a falta e completa o acesso; o `mem_translate`, que não
  acessa, apenas a informa.

### Page fault, swap e substituição

No page fault, o gerenciador segue os passos de §7.4:

1. usa a moldura livre de menor número, se houver;
2. senão, escolhe uma vítima pela política de substituição;
3. se a vítima foi **modificada** (bit M), grava-a no swap. Uma vítima limpa
   não é regravada: ou a cópia que ela já tem no swap continua valendo, ou
   ela nunca teve conteúdo e é descartada;
4. marca a vítima como ausente na tabela de páginas do dono;
5. carrega a página pedida, do swap se ela já esteve lá, ou zerada no
   primeiro acesso;
6. atualiza a tabela e as estatísticas.

O tratamento confirma, antes de mudar qualquer coisa, que há slot de swap
para a vítima. Com o swap cheio, o acesso falha e nada muda.

- **LRU** (padrão): a vítima é a página usada há mais tempo. O "tempo" é um
  contador lógico (`t=` na saída) que avança a cada acesso, sem relógio real.
  Como cada acesso recebe um valor único, não há empates; ainda assim a
  escolha usa (último uso, número da moldura), determinística por
  construção. A vítima pode ser de outro processo: a substituição é global.
- **Segunda Chance** (`mem_policy segunda-chance`): um ponteiro percorre as
  molduras em ordem. Uma página com o bit R ligado tem o bit desligado e é
  poupada uma vez; a primeira com o bit desligado é a vítima.

O swap é armazenamento secundário simulado, com um slot por página. Uma
página guarda o seu slot mesmo depois de voltar para a RAM; se não for
modificada, a próxima remoção não precisa regravá-la. O conteúdo não é
simulado byte a byte: cada página tem uma **versão**, que sobe a cada escrita
e viaja com ela pelo swap. Os testes usam essa versão para provar que
nenhuma escrita se perde.

Cada page-out e page-in vira uma **requisição de E/S** para a partição de
swap, nas últimas trilhas do HDD (as trilhas 180 a 199, num disco de 200).
`io_schedule` as atende junto com as do sistema de arquivos.

### Fragmentação

`mem_stats` relata a fragmentação separadamente:

- **interna**, por processo e no total: bytes sem uso na última página de
  cada espaço de endereçamento;
- **externa**: não se aplica às molduras, que têm todas o mesmo tamanho; na
  região reservada contígua, é a fração do espaço livre fora do maior
  intervalo.

### Invariantes verificados

Os testes conferem, depois de cada operação de sequências aleatórias:

- a região reservada não tem sobreposições, e livre + ocupado = capacidade;
- cada linha de tabela de segmentos aponta para um segmento existente, que
  não está em outra tabela;
- cada moldura contém no máximo uma página;
- as tabelas de páginas e o mapa de molduras concordam;
- cada slot de swap pertence à página que o cita;
- a versão de cada página é a da sua última escrita.

## Processos (etapa 5)

### Ciclo de vida

```text
NOVO ──chegada──▶ PRONTO ──despacho──▶ EXECUTANDO ──fim do burst──▶ CONCLUIDO
                    ▲  ◀──quantum ou preempção──┘    │
                    │                                │ espera
                    └──────── fim da espera ── BLOQUEADO
```

Qualquer outra mudança de estado é recusada (`transição inválida`). Cada
mudança fecha o intervalo do estado anterior, e as métricas vêm desses
intervalos.

### Relógio e escalonamento

O tempo é o relógio lógico compartilhado, em ms: **1 tick = 1 ms**, sem
`sleep()`. Ele só avança com `proc_run` e `proc_step`. Cada tick `[t, t+1)`
segue sempre esta ordem, o que torna a execução reproduzível:

1. processos com chegada até `t` passam a PRONTO, em ordem de PID;
2. **preempção por prioridade** (ligada por padrão): se há um pronto de
   prioridade **estritamente** mais alta, o que executa volta ao **fim** da
   sua fila, com o quantum zerado;
3. com a CPU livre, é despachada a cabeça da fila não vazia de maior
   prioridade;
4. o processo em execução consome 1 ms de CPU;
5. em `t+1`, ele conclui se o burst acabou, ou volta ao fim da sua fila se
   usou o quantum inteiro (Round-Robin).

Prioridade **menor é mais alta**: 1 vem antes de 5. Dentro de cada nível,
a fila é FIFO. O quantum padrão é 3 ms (`--quantum` ou `proc_sched`). Sem
preempção, um processo mais prioritário espera o atual esgotar o quantum.

```text
root@simso:/> proc_timeline
       0
    ms 0123456789
    P1 ###...##
    P2  ..#....##
    P3     ##
   CPU 1112331122
legenda: # executando, . pronto, b bloqueado; CPU: PID ou - ociosa
```

Não há envelhecimento (*aging*): um processo de prioridade baixa pode esperar
indefinidamente enquanto chegarem processos mais prioritários (starvation).

### Syscalls e E/S

Uma syscall do perfil (`--syscall 2:read:120`) acontece quando o processo
completa aquele tempo de CPU: ela submete uma requisição ao serviço de E/S
(etapa 2) e leva o processo a BLOQUEADO, registrando o instante e o motivo
(`E/S #3`).

Quem decide **quando** a E/S termina é o **driver de disco**, a única fonte
desse instante. A cada tick, com o disco livre, ele pega a próxima
requisição da fila pelo algoritmo configurado (FCFS, SSTF, SCAN ou C-SCAN) e
calcula a duração:

```text
duração = ⌈deslocamento da cabeça ÷ 20 trilhas por ms⌉ + 1 ms de transferência
```

No tick da conclusão, o processo volta a PRONTO, no fim da fila da sua
prioridade. O disco atende uma requisição por vez; as demais esperam na fila,
e é aí que o algoritmo faz diferença.

```text
t=2: P2 (backup) faz syscall de gravação (bloco 40, na trilha 7) → requisição #1; BLOQUEADO
t=2: disco: inicia a requisição #1 (trilha 7, deslocamento de 7 trilhas): conclusão em 4 ms
t=4: disco: requisição #1 concluída após 2 ms
t=4: P2 (backup) desbloqueia (E/S #1 concluída)
```

Se a fila for atendida em lote com `io_schedule`, as requisições contam como
concluídas naquele instante. Se for descartada (`io_clear`, `fs_format`), os
processos que esperavam são liberados com a E/S marcada como descartada.
Assim, ninguém fica bloqueado para sempre. Se nenhum processo puder progredir,
a simulação para com `simulação travada`.

### Memória

- Um processo `normal` com `--memory` recebe, na criação, um espaço de
  endereçamento paginado (etapa 4), com o próprio PID. A cada ms de CPU, ele
  acessa a próxima página de `--refs`, em ciclo, pelo gerenciador de memória:
  LRU, page faults e swap, com as requisições de swap indo para o disco.
- Um processo `critical` recebe uma **tabela de segmentos** (`P<pid>`) na
  região reservada e não tem paginação: com `--memory`, um segmento; com
  `--segments`, vários (ver "Segmentação").
- A memória é liberada quando o processo conclui.
- O PID de um processo nunca colide com um espaço criado à mão com
  `mem_create`.
- `proc_metrics` mostra acessos e page faults por processo.

### Threads

O modelo é o do Linux: o escalonador opera sobre **tarefas**, e um processo
é um grupo de tarefas que dividem a memória.

- Todo processo nasce com uma thread, a **principal**, cujo identificador é o
  próprio PID. `proc_thread 1 worker --burst 4` cria mais uma no processo 1.
- Cada thread recebe um **TID** da mesma numeração dos PIDs (o próximo
  processo pula os TIDs usados) e guarda o **TGID**, o PID do processo.
- Cada thread tem estado, burst, perfil de páginas, syscalls e mutexes
  próprios: é ela que é escalonada, bloqueia e conclui. Uma thread bloqueada
  em E/S não para as outras do mesmo processo.
- A thread **herda** prioridade, tipo e memória do processo. As páginas que
  ela acessa são as do espaço de endereçamento do processo (chave TGID): uma
  página carregada pela principal é acerto para a worker.
- A memória só é liberada quando a **última** thread conclui.
- Uma troca de contexto entre threads do mesmo processo é anotada e contada
  à parte, porque é mais barata: não troca o espaço de endereçamento.
- Nas saídas, a principal aparece como `P1`, e as demais como `T5 de P1`.

```text
t=48: P9 (servidor) libera o mutex fila; a posse passa a T10 de P9, o primeiro da fila
t=49: despacho de T10 de P9 (worker) (prioridade 3) (troca de contexto entre threads do mesmo processo)
```

`proc_metrics` mostra as métricas de cada thread e, para processos com mais de
uma, uma tabela "por processo" que soma CPU e espera das threads; o
turnaround do processo vai da chegada até a conclusão da última thread.

### Mutex

Quem adquire e libera o mutex é a **thread**. Disputar um mutex ocupado
bloqueia só a thread que pediu; as outras do mesmo processo continuam.

- `--lock 1:conta` num mutex livre: o processo passa a ser o **dono** e
  continua executando.
- Num mutex ocupado: o processo vai para BLOQUEADO (`mutex conta`) e entra no
  fim da **fila FIFO** do mutex.
- `--unlock`: só o dono libera. Havendo fila, a posse passa **diretamente** ao
  primeiro dela, que volta a PRONTO já como dono; ninguém fura a fila.
- O perfil é validado antes de criar o processo: cada `lock` precisa do seu
  `unlock` antes do fim do burst, o mutex não é recursivo, e cada ponto do
  burst tem no máximo um evento (mutex ou syscall).

```text
t=7: P1 (depositante) libera o mutex conta; a posse passa a P2, o primeiro da fila
t=7: P2 (sacador) desbloqueia (recebeu o mutex conta)
```

Dois processos que travam mutexes em ordem inversa entram em **deadlock**. O
simulador não o evita; ele o detecta, para e explica:

```text
erro: nenhum processo pode progredir em 75 ms (deadlock?): bloqueados sem nada
que os libere: P16 espera o mutex y, com P17, P17 espera o mutex x, com P16
```

### Carga aleatória

`proc_random N` cria N processos com burst, prioridade, chegada, memória,
páginas e, às vezes, uma syscall sorteados. Os valores vêm do gerador do
simulador, semeado por `--seed` (padrão 42), ou de uma semente própria
(`proc_random 5 --seed 7`). A mesma semente gera os mesmos processos e, como o
escalonamento é determinístico, a mesma linha do tempo. A carga aleatória não
usa mutexes, para não criar deadlocks por acaso.

### Métricas

| Métrica | Definição |
|---|---|
| turnaround (TAT) | conclusão − chegada |
| espera (WT) | soma dos intervalos em PRONTO (não conta execução, bloqueio nem o tempo antes da chegada) |
| resposta | primeiro despacho − chegada |
| CPU | soma dos intervalos em EXECUTANDO |
| utilização | ms com algum processo executando ÷ janela observada |

- A **janela observada** vai da primeira chegada à última conclusão (ou até
  agora, se ainda há processos ativos).
- **Troca de contexto** é cada despacho de uma thread **diferente** da última
  que executou. O primeiro despacho não conta, e a CPU ociosa não é uma
  entidade: "P1 → ociosa → P1" não é troca, "P1 → ociosa → P2" é.
- As médias usam só os processos concluídos.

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

![Arquitetura do simulador: interface de linha de comando, Simulator, os cinco subsistemas e o domínio compartilhado, com as integrações entre as etapas](docs/arquitetura.png)

Monólito modular: um único programa, dividido em pacotes com
responsabilidades delimitadas. Na figura, as setas contínuas são chamadas
diretas entre serviços; as tracejadas são eventos no `EventBus`, por isso o
sistema de arquivos e a memória não dependem da E/S. A versão vetorial está
em [`docs/arquitetura.svg`](docs/arquitetura.svg).

```text
src/simulador_so/
├── __main__.py           # python -m simulador_so
├── app.py                # Simulator: contexto único e composição dos serviços
├── config.py             # configuração imutável e validada
├── session.py            # sessão: diretório de trabalho
├── domain/               # independente da interface
│   ├── errors.py         # hierarquia de exceções
│   ├── validation.py     # validações reutilizáveis de argumentos
│   ├── units.py          # unidades, conversão e formatação
│   ├── clock.py          # relógio lógico (SimulationClock)
│   └── events.py         # eventos de domínio e barramento (EventBus)
├── filesystem/           # etapa 1
│   ├── models.py         # Directory, File (inode) e metadados
│   ├── path_resolver.py  # validação de nomes e resolução de caminhos
│   ├── block_device.py   # disco de blocos com CRC32; recusa dupla alocação/liberação
│   ├── allocation.py     # AllocationStrategy, alocação indexada e contígua, compactação
│   ├── service.py        # FileSystemService: único ponto que altera árvore e disco
│   └── diagnostics.py    # invariantes e relatório de ocupação do disco
├── security/             # etapa 3
│   ├── identity.py       # usuários, grupos e o cadastro (IdentityStore)
│   ├── authentication.py # hash PBKDF2, verificação e bloqueio de contas
│   ├── permissions.py    # Credentials, regra rwx e ACL (decide), modos
│   ├── access.py         # AccessControl: credenciais da sessão e modo núcleo
│   ├── encryption.py     # KeyStore: chaves por arquivo e AES-GCM
│   ├── integrity.py      # hashes de referência e antivírus
│   ├── audit.py          # log de auditoria
│   └── service.py        # SecurityService: sessão, administração, auditoria
├── memory/               # etapa 4
│   ├── reserved.py       # região reservada: first-fit/best-fit, liberação, compactação
│   ├── paging.py         # tabelas de páginas, tradução, page fault, swap, LRU e Segunda Chance
│   ├── segmentation.py   # tabelas de segmentos: base, limite e proteção
│   └── service.py        # MemoryService: as duas regiões e eventos memory/...
├── processes/            # etapa 5
│   ├── models.py         # tarefas (threads, TID/TGID), estados, transições, syscalls e mutex
│   ├── service.py        # ProcessManager: ticks, filas por prioridade, Round-Robin, métricas
│   ├── sync.py           # MutexTable: dono, fila FIFO e passagem de posse
│   └── workload.py       # carga aleatória reproduzível pela semente
├── io/                   # etapa 2
│   ├── models.py         # DiskRequest, Movement, ScheduleResult e enums
│   ├── disk.py           # HDD: trilhas, cabeça e conversão bloco → trilha
│   ├── scheduler.py      # FCFS, SSTF, SCAN e C-SCAN (funções puras)
│   ├── service.py        # IOService: fila, histórico e assinatura dos eventos do FS e do swap
│   ├── driver.py         # DiskDriver: atende uma requisição por vez, com tempo (etapa 5)
│   ├── raid.py           # RaidArray: RAID 0/1/5, paridade XOR, falha e reconstrução
│   ├── ssd.py            # SSD: páginas, apagamento, coleta de lixo e wear leveling
│   └── storage.py        # StorageLab: o arranjo RAID e o SSD da sessão
└── interfaces/
    ├── web.py            # WebSession: o shell, uma linha por vez, para o Pyodide
    └── cli/              # só tradução de texto e apresentação
        ├── commands.py       # tipos e registro de comandos
        ├── catalog.py        # reúne os comandos de todas as etapas
        ├── general_commands.py
        ├── fs_commands.py
        ├── fs_renderer.py
        ├── io_commands.py
        ├── io_renderer.py
        ├── storage_commands.py
        ├── storage_renderer.py
        ├── security_commands.py
        ├── memory_commands.py
        ├── memory_renderer.py
        ├── process_commands.py
        ├── process_renderer.py
        ├── parser.py         # argumentos do programa e linhas da sessão
        ├── renderer.py       # formatação da saída
        └── shell.py          # modos interativo e script; main()

web/
├── index.html            # terminal no navegador (Pyodide)
└── build.py              # monta o site publicado no GitHub Pages
```


As dependências seguem uma direção: a interface chama serviços, e serviços
operam sobre o domínio. O domínio não importa a CLI, e a CLI não contém
regra de negócio. Os serviços podem ser chamados diretamente, sem passar
pelo terminal, o que é como os testes os exercitam.

`Simulator` é a única fonte de verdade do estado simulado. Relógio e
gerador pseudoaleatório são injetáveis, para que os testes controlem tempo
e aleatoriedade.

## Testes e validação

### Comandos

```bash
python -m pytest              # suíte completa (cerca de 20 s)
ruff check .                  # lint
ruff format --check .         # formatação
mypy --strict src             # tipagem estática
python -m simulador_so --help # verificação rápida da CLI
```

### Organização

| Pasta | O que cobre |
|---|---|
| `tests/unit` | regras isoladas: caminhos, alocadores, `mv`, escalonadores de disco, XOR do RAID, permissões, ACL, PBKDF2, AES-GCM, região reservada, segmentação, LRU, Round-Robin, threads, mutex, sessão web |
| `tests/acceptance` | o programa pela CLI, os cenários de cada etapa e os fluxos entre etapas (`test_end_to_end.py`) |
| `tests/invariants.py` | verificador global dos invariantes de §11.2, usado pelos testes ponta a ponta |

### Relatório

Na entrega final, a suíte tem **1192 testes** (1060 unitários e 132 de
aceitação), todos passando, também no GitHub Actions a cada push. `ruff check`, `ruff format --check` e
`mypy --strict src` passam sem avisos, e o código compila no Python 3.11.

Além dos casos fixos, há três tipos de verificação que procuram defeitos que
um exemplo escolhido à mão não pegaria:

- **Propriedades contra modelos de referência**, com sementes fixas e,
  portanto, reproduzíveis:
  - o sistema de arquivos, comparado a um modelo independente nas duas
    estratégias de alocação;
  - o RAID, comparado a um dicionário;
  - a integridade dos dados no SSD;
  - a região reservada, comparada a um mapa de ocupação byte a byte;
  - o LRU, comparado a uma lista ordenada por uso;
  - a exclusão mútua do mutex: a cada tick, quem executa a seção crítica é
    o dono.
- **Invariantes globais** (§11.2): cargas aleatórias que misturam arquivos,
  criptografia, região reservada, paginação, processos com E/S e mutex, e
  E/S em lote ou descartada. Depois de **cada** operação, o verificador
  confere:
  - nenhum bloco tem dois donos, e nenhum bloco liberado continua
    referenciado;
  - só arquivos cifrados vivos têm chave, e todo conteúdo armazenado tem
    hash de referência;
  - livre + ocupado = capacidade na região reservada;
  - cada moldura tem no máximo uma página, e as tabelas de páginas concordam
    com o mapa de molduras;
  - cada processo está em um único estado, coerente com as filas, e um
    processo concluído nunca volta à fila;
  - todo bloqueio tem uma causa real;
  - cada mutex tem no máximo um dono;
  - uma operação que falha não deixa efeitos parciais.
- **Mutação**: em cada etapa, cada proteção importante foi desativada de
  propósito, uma de cada vez (por exemplo, uma permissão ignorada, o LRU
  trocado por MRU, a fila do mutex invertida), e a suíte foi rodada para
  confirmar que algum teste falha. Quando uma mutação passava, o teste que
  faltava foi escrito.

O verificador global encontrou um defeito real na integração final:
depois de um `io_schedule` em lote, o driver de disco ainda não tinha
entregue a conclusão a um processo bloqueado, e a simulação acusava
"travada" por engano. A correção vem com um teste de regressão.

### Cenários de demonstração

Cada cenário começa de um estado conhecido, com semente fixa, e a sua saída
é verificada por testes, inclusive a reprodutibilidade (duas execuções dão
a mesma saída). Os números vêm do estado real do simulador.

| Cenário | Mostra |
|---|---|
| [`etapa0_fundacao.txt`](tests/acceptance/scenarios/etapa0_fundacao.txt) | sessão, ajuda e formato de script |
| [`etapa1_fs.txt`](tests/acceptance/scenarios/etapa1_fs.txt) | árvore, caminhos e operações do sistema de arquivos |
| [`etapa1_alocacao.txt`](tests/acceptance/scenarios/etapa1_alocacao.txt) | alocação indexada e fragmentação |
| [`etapa1_contigua.txt`](tests/acceptance/scenarios/etapa1_contigua.txt) | alocação contígua, fragmentação externa e compactação |
| [`etapa2_io.txt`](tests/acceptance/scenarios/etapa2_io.txt) | requisições do FS e FCFS, SSTF, SCAN e C-SCAN |
| [`etapa2_armazenamento.txt`](tests/acceptance/scenarios/etapa2_armazenamento.txt) | RAID 0/1/5, falha e reconstrução, SSD com coleta de lixo |
| [`etapa3_seguranca.txt`](tests/acceptance/scenarios/etapa3_seguranca.txt) | usuários, matriz rwx, criptografia e antivírus |
| [`etapa4_memoria.txt`](tests/acceptance/scenarios/etapa4_memoria.txt) | região reservada, paginação, LRU e swap |
| [`etapa5_processos.txt`](tests/acceptance/scenarios/etapa5_processos.txt) | escalonamento, syscalls, memória, mutex e deadlock |
| [`integracao_completa.txt`](tests/acceptance/scenarios/integracao_completa.txt) | as cinco etapas numa única sessão |

```bash
python -m simulador_so --script tests/acceptance/scenarios/etapa5_processos.txt
```

### Como os exemplos da atividade foram tratados (§13)

Os exemplos da atividade serviram de referência de formato e de
comportamento. Os números exibidos são sempre calculados pelo simulador:

1. **Fragmentação interna**: um arquivo de 10 KiB em blocos de 4 KiB ocupa
   12 KiB e desperdiça 2 KiB. A saída informa os dois percentuais
   separadamente: 50% do último bloco e 16,7% do espaço alocado.
2. **Bloco de índice**: aparece como overhead de metadados, separado dos
   blocos de dados, e não entra na conta de fragmentação.
3. **Fragmentação externa na alocação indexada**: blocos livres dispersos
   continuam utilizáveis, e o relatório não recomenda compactação nesse
   caso. A compactação só existe na alocação contígua, onde faz diferença.
4. **RAID 5**: exige pelo menos três discos e tolera uma falha. O
   mapeamento da paridade distribuída é mostrado explicitamente (a paridade
   do stripe `s` fica no disco `n − 1 − (s mod n)`).
5. **SSTF**: o conjunto de trilhas do exemplo totaliza 208 trilhas, com
   desempate determinístico; há um teste fixando esse total.
6. **Memória**: as molduras não sofrem fragmentação externa; só a região
   reservada contígua sofre, e o relatório separa as duas.
7. **Processos**: as linhas do tempo vêm de uma política única e
   determinística (§8.4). Um processo bloqueado nunca executa, e o
   desbloqueio acontece no instante em que o driver de disco conclui a E/S.
8. **Métricas**: espera, turnaround e utilização vêm dos intervalos
   efetivos de cada estado, não de fórmulas que ignorem bloqueios; os testes
   conferem cenários calculados à mão.

## Limitações

O objetivo é demonstrar os conceitos de Sistemas Operacionais num simulador
consistente, testável e explicável, não construir um sistema operacional.
O que é **abstraído**:

- tudo roda num único processo Python, com um único fluxo de execução: a
  "concorrência" é intercalada pelo escalonador, tick a tick, e não há
  paralelismo real;
- o tempo é um relógio lógico em ms; nada depende do relógio real;
- disco, RAM e dispositivos são estruturas em memória: não há hardware,
  interrupções nem drivers reais;
- a segurança (senhas, permissões, criptografia, integridade) protege o
  estado simulado contra os usuários do simulador, não dados reais contra
  quem executa o programa.

As simplificações e o que não foi implementado, por etapa:

- O estado não é persistido entre sessões. Persistência opcional em JSON,
  com versão de esquema, pode ser acrescentada no futuro; `pickle` não será
  usado para arquivos fornecidos por usuários.
- O histórico de eventos é mantido inteiro em memória: adequado a sessões
  didáticas, não a execuções longas.
- As mensagens internas do `argparse` foram traduzidas apenas nos casos
  mais comuns; mensagens raras podem aparecer em inglês.
- Entrada/Saída:
  - o sistema de arquivos usa um único HDD; o RAID e o SSD são dispositivos
    de laboratório, independentes do FS, criados por comando;
  - RAID: não há cache, RAID 4/6/10 nem proteção contra queda no meio de
    uma gravação (o *write hole*); um membro que falha perde todo o conteúdo
    e só é reconstruído quando o usuário pede;
  - SSD: não reproduz firmware real, FTL completo, coleta em segundo plano,
    TRIM, ECC nem retirada de blocos gastos; o limite de ciclos só é usado
    para relatar a vida útil consumida;
  - o atendimento mede apenas o deslocamento da cabeça, em trilhas: não há
    tempo de busca, rotação ou transferência, e o relógio lógico não avança
    ao atender a fila (o tempo de E/S entra com os processos, na etapa 5);
  - número de trilhas, posição inicial e algoritmo padrão vêm da
    configuração (`IOConfig`) e não têm opção de linha de comando;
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
  - não há renomear/mover;
  - `rmdir` não tem modo recursivo; diretórios são esvaziados entrada a
    entrada;
  - `write_file` sobrescreve o conteúdo inteiro de um arquivo existente; não
    há escrita parcial nem acréscimo ao final;
  - `mkdir -p` não aceita `..` depois de um componente que ainda não existe
    (ex.: `mkdir -p /novo/../x`).
- Segurança:
  - é didática: protege o estado simulado dentro do processo, não dados
    reais (ver o aviso em "Segurança");
  - não há bits especiais (setuid, setgid, sticky), `umask` nem modo
    simbólico no `chmod` (`u+x`): só octal;
  - a ACL não tem entradas *default* (herança para o que for criado dentro
    de um diretório);
  - não há `su`/`sudo`: trocar de usuário é um novo `login`;
  - não há remoção de usuários ou grupos nem retirada de membros;
  - as credenciais (grupos) são fixadas no login; o bloqueio de conta é
    por falhas seguidas, sem expiração por tempo;
  - como no Linux, só administradores mudam o dono de um arquivo; o dono
    pode mudar o grupo, para um grupo do qual faz parte;
  - arquivos novos recebem o grupo primário de quem os criou (não há o bit
    setgid em diretórios para herdar o grupo do diretório).
  - o cofre de chaves vive na memória do mesmo processo; num sistema real
    ficaria num módulo de hardware (TPM, Secure Enclave) ou seria derivado
    da senha do usuário. Não há rotação de chaves;
  - o antivírus só detecta e recomenda: não há quarentena automática, reparo
    nem backup para restaurar;
  - o hash de referência é atualizado por eventos internos do sistema de
    arquivos: quem executa código no mesmo processo poderia forjá-los;
  - `disk_corrupt` e `disk_tamper` atuam só em blocos de dados com conteúdo
    armazenado (não em blocos de índice nem de metadados).
- Memória:
  - a região reservada trabalha com granularidade de byte, sem alinhamento;
  - o conteúdo das páginas não é simulado byte a byte, só a sua versão;
  - não há compartilhamento de páginas entre processos, proteção por página
    (leitura/escrita/execução) nem TLB;
  - a substituição é global; não há conjuntos de trabalho nem cotas por
    processo;
  - o swap compartilha as trilhas finais do HDD com o mapeamento dos blocos
    do sistema de arquivos;
  - os comandos de memória não passam pelo controle de acesso da etapa 3:
    qualquer sessão, mesmo sem usuário autenticado, pode reservar e liberar
    segmentos.
- Processos:
  - não há envelhecimento de prioridade (*aging*) nem mudança de prioridade
    depois da criação;
  - a preempção acontece só nas fronteiras de tick (1 ms);
  - o page fault é tratado sem bloquear o processo: as requisições de swap
    vão para a fila do disco, mas o processo continua executando;
  - processos críticos não acessam páginas (a região reservada não é
    paginada) e seus acessos a segmentos são feitos com `mem_seg_access`, não
    pelo perfil do processo;
  - as threads são de núcleo e não há criação dinâmica a partir de outra
    thread em execução; não há semáforos nem variáveis de condição, e o mutex
    não é recursivo;
  - deadlocks são detectados quando a simulação trava, mas não são evitados
    nem desfeitos.
