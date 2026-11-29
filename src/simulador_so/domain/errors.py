"""Hierarquia de exceções do simulador.

Toda falha *prevista* de uma operação simulada (argumento inválido, recurso
inexistente, falta de espaço etc.) é uma subclasse de :class:`SimulatorError`.
A interface captura apenas essa família e a apresenta como mensagem de erro.
Qualquer outra exceção indica defeito do próprio simulador e não deve ser
mascarada.

Cada subsistema define suas exceções específicas como subclasses destas.
"""


class SimulatorError(Exception):
    """Base de todas as falhas previstas do simulador.

    ``code`` é um identificador estável, útil em testes e relatórios;
    ``message`` é o texto destinado ao usuário.
    """

    code: str = "erro"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class InvalidArgument(SimulatorError):
    """Um argumento recebido não é válido para a operação."""

    code = "argumento_invalido"


class ConfigurationError(SimulatorError):
    """A configuração do simulador é inconsistente ou inválida."""

    code = "configuracao_invalida"


# --- Sistema de arquivos -----------------------------------------------------


class FileSystemError(SimulatorError):
    """Base das falhas do sistema de arquivos simulado."""

    code = "erro_fs"


class InvalidPath(FileSystemError):
    """O caminho ou o nome é sintaticamente inválido."""

    code = "caminho_invalido"


class NotFound(FileSystemError):
    """Um componente do caminho não existe."""

    code = "nao_encontrado"


class AlreadyExists(FileSystemError):
    """Já existe uma entrada com esse nome no diretório."""

    code = "ja_existe"


class NotDirectory(FileSystemError):
    """A operação exige um diretório, mas o caminho aponta para um arquivo."""

    code = "nao_e_diretorio"


class IsDirectory(FileSystemError):
    """A operação exige um arquivo, mas o caminho aponta para um diretório."""

    code = "e_diretorio"


class DirectoryNotEmpty(FileSystemError):
    """O diretório ainda contém entradas."""

    code = "diretorio_nao_vazio"


class DirectoryBusy(FileSystemError):
    """O diretório não pode ser removido: é a raiz ou está em uso pela sessão."""

    code = "diretorio_em_uso"


class NoSpace(FileSystemError):
    """Não há blocos livres suficientes no disco simulado."""

    code = "sem_espaco"


class FragmentedSpace(NoSpace):
    """Há blocos livres suficientes no total, mas nenhum trecho contíguo do
    tamanho pedido: a condição de **fragmentação externa**."""

    code = "espaco_fragmentado"


class CompactionNotApplicable(FileSystemError):
    """A estratégia de alocação em uso não se beneficia de compactação."""

    code = "compactacao_nao_aplicavel"


class FileTooLarge(FileSystemError):
    """O tamanho pedido excede o máximo que a estratégia de alocação endereça."""

    code = "arquivo_grande_demais"


class StorageError(SimulatorError):
    """Base das falhas dos dispositivos de armazenamento (RAID, SSD)."""

    code = "erro_armazenamento"


class DataUnavailable(StorageError):
    """O arranjo perdeu membros demais: os dados não podem ser lidos nem gravados."""

    code = "dados_indisponiveis"


class RebuildNotPossible(StorageError):
    """A reconstrução de um membro não é possível no estado atual do arranjo."""

    code = "reconstrucao_impossivel"


class AllocationConflict(FileSystemError):
    """Tentativa de alocar um bloco ocupado ou liberar um bloco que não é do
    proprietário (dupla alocação ou dupla liberação)."""

    code = "conflito_de_alocacao"


# --- Segurança ---------------------------------------------------------------


class SecurityError(SimulatorError):
    """Base das falhas de segurança e proteção."""

    code = "erro_seguranca"


class AuthenticationFailed(SecurityError):
    """Credenciais recusadas. A mensagem é sempre genérica: não revela se o
    usuário existe, se a senha estava errada ou se a conta está bloqueada."""

    code = "autenticacao_falhou"


class AuthenticationRequired(SecurityError):
    """A operação exige um usuário autenticado na sessão."""

    code = "autenticacao_necessaria"


class PermissionDenied(SecurityError):
    """O usuário autenticado não tem permissão para a operação."""

    code = "permissao_negada"


class UnknownPrincipal(SecurityError):
    """Usuário ou grupo inexistente (em operações administrativas)."""

    code = "usuario_ou_grupo_inexistente"


class DecryptionFailed(SecurityError):
    """O conteúdo cifrado não passou na verificação de autenticidade: chave
    incorreta ou dados adulterados."""

    code = "falha_na_decifragem"


class CorruptedBlock(SecurityError):
    """Um bloco lido não confere com a própria soma de verificação (CRC32)."""

    code = "bloco_corrompido"


# --- Memória --------------------------------------------------------------------


class MemoryFault(SimulatorError):
    """Base das falhas do gerenciador de memória."""

    code = "erro_memoria"


class InsufficientContiguousMemory(MemoryFault):
    """Não há intervalo livre contíguo do tamanho pedido na região reservada.

    Pode ocorrer mesmo com memória livre total suficiente: é a fragmentação
    externa.
    """

    code = "memoria_contigua_insuficiente"


class SegmentNotFound(MemoryFault):
    code = "segmento_inexistente"


class FixedSegment(MemoryFault):
    """Operação não permitida sobre um segmento fixo (ex.: o núcleo)."""

    code = "segmento_fixo"


class PageFault(MemoryFault):
    """A página é válida, mas não está residente em nenhuma moldura.

    Não é um erro do programa: o gerenciador trata a falta carregando a
    página. Só aparece para quem pede uma tradução sem acesso (``translate``).
    """

    code = "page_fault"


class InvalidAddress(MemoryFault):
    """Endereço fora do espaço lógico do processo: violação de proteção."""

    code = "endereco_invalido"


class UnknownAddressSpace(MemoryFault):
    code = "processo_sem_espaco_de_enderecamento"


class SwapFull(MemoryFault):
    """Não há slot de swap para salvar uma página modificada."""

    code = "swap_cheio"


# --- Processos ------------------------------------------------------------------


class ProcessError(SimulatorError):
    """Base das falhas do gerenciador de processos."""

    code = "erro_processo"


class InvalidTransition(ProcessError):
    """Mudança de estado não permitida pelo ciclo de vida do processo."""

    code = "transicao_invalida"


class UnknownProcess(ProcessError):
    code = "processo_inexistente"


class SimulationStalled(ProcessError):
    """A simulação não pode avançar: há processos, mas nenhum progride."""

    code = "simulacao_travada"
