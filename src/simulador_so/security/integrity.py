"""Integridade dos arquivos e antivírus simulado.

Três verificações independentes, que o relatório mantém separadas:

1. **corrupção acidental**: o CRC32 gravado em cada bloco não confere com os
   bytes. Pega erros da mídia, mas não um atacante, que pode recalcular o CRC;
2. **divergência do hash de referência**: o SHA-256 dos bytes de um bloco
   difere do registrado na última gravação legítima, mesmo com o CRC válido.
   Indica alteração feita por fora do sistema de arquivos;
3. **assinatura de amostra**: o conteúdo (em claro, decifrado se preciso)
   contém a string de teste :data:`TEST_SIGNATURE`. É texto inofensivo, no
   espírito do arquivo de teste EICAR, e não código executável.

O :class:`IntegrityMonitor` é um componente do núcleo. Ele só atualiza as
referências ao observar gravações feitas **pelo sistema de arquivos**, que já
passaram pela checagem de permissões. Nenhum comando altera as referências
diretamente: um usuário sem privilégio não consegue trocar o conteúdo e o
hash ao mesmo tempo. Alterar blocos por fora (``disk_tamper``) não atualiza
a referência, e é isso que a varredura detecta.
"""

import hashlib
from dataclasses import dataclass
from enum import Enum

from simulador_so.domain.errors import DecryptionFailed
from simulador_so.domain.events import Event, EventBus
from simulador_so.filesystem.block_device import BlockInfo
from simulador_so.filesystem.diagnostics import iter_files
from simulador_so.filesystem.models import ContentMode, File
from simulador_so.filesystem.service import FileSystemService
from simulador_so.security.encryption import NONCE_SIZE, KeyStore

TEST_SIGNATURE = b"SIMSO-TESTE-ASSINATURA-INOFENSIVA"
"""Assinatura de laboratório procurada pelo antivírus (texto inofensivo)."""

_REFERENCE_EVENTS = frozenset(
    {"fs/file_written", "fs/file_encrypted", "fs/file_decrypted"}
)
_DROP_EVENTS = frozenset({"fs/file_created", "fs/file_deleted"})


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class FileReference:
    """Hashes registrados na última gravação legítima de um arquivo."""

    inode: int
    block_hashes: tuple[str, ...]
    """SHA-256 de cada bloco de dados, pela posição no arquivo."""
    content_hash: str
    """SHA-256 de todos os bytes gravados, em ordem."""


class AlertKind(Enum):
    CORRUPTION = "corrupção acidental"
    TAMPERING = "divergência do hash de referência"
    SIGNATURE = "assinatura de amostra maliciosa (teste)"


RECOMMENDED_ACTION = {
    AlertKind.CORRUPTION: (
        "restaurar o arquivo de um backup; se voltar a ocorrer, substituir o disco"
    ),
    AlertKind.TAMPERING: (
        "isolar o arquivo, investigar a origem da alteração e restaurar de um "
        "backup confiável"
    ),
    AlertKind.SIGNATURE: (
        "colocar o arquivo em quarentena e removê-lo (é uma amostra de laboratório)"
    ),
}


@dataclass(frozen=True, slots=True)
class Alert:
    kind: AlertKind
    path: str
    blocks: tuple[int, ...]
    detail: str

    @property
    def action(self) -> str:
        return RECOMMENDED_ACTION[self.kind]


@dataclass(frozen=True, slots=True)
class ScanReport:
    files_scanned: int
    blocks_checked: int
    alerts: tuple[Alert, ...]

    @property
    def clean(self) -> bool:
        return not self.alerts


class IntegrityMonitor:
    """Mantém o hash de referência de cada arquivo com conteúdo armazenado."""

    def __init__(self, events: EventBus, filesystem: FileSystemService) -> None:
        self._filesystem = filesystem
        self._references: dict[int, FileReference] = {}
        events.subscribe(self._on_event)

    def reference(self, inode: int) -> FileReference | None:
        return self._references.get(inode)

    def __len__(self) -> int:
        return len(self._references)

    def _on_event(self, event: Event) -> None:
        if event.name == "fs/formatted":
            self._references.clear()
            return
        inode = event.data.get("inode")
        if not isinstance(inode, int):
            return
        if event.name in _DROP_EVENTS:
            self._references.pop(inode, None)
        elif event.name in _REFERENCE_EVENTS:
            self._references[inode] = self._measure(inode, event.data["data_blocks"])

    def _measure(self, inode: int, blocks: object) -> FileReference:
        assert isinstance(blocks, tuple)
        device = self._filesystem.device
        chunks = [device.read(block) or b"" for block in blocks]
        return FileReference(
            inode,
            tuple(sha256(chunk) for chunk in chunks),
            sha256(b"".join(chunks)),
        )


class Antivirus:
    """Varredura do disco: CRC, hash de referência e assinatura de teste.

    Lê os blocos brutos diretamente, por isso deve rodar em modo núcleo
    (quem chama, o :class:`SecurityService`, cuida da elevação e da auditoria).
    """

    def __init__(
        self,
        filesystem: FileSystemService,
        monitor: IntegrityMonitor,
        keys: KeyStore,
        signature: bytes = TEST_SIGNATURE,
    ) -> None:
        self._filesystem = filesystem
        self._monitor = monitor
        self._keys = keys
        self._signature = signature

    def scan(self) -> ScanReport:
        alerts: list[Alert] = []
        files = blocks_checked = 0
        for file in iter_files(self._filesystem.root):
            files += 1
            file_alerts, checked = self._scan_file(file)
            alerts.extend(file_alerts)
            blocks_checked += checked
        return ScanReport(files, blocks_checked, tuple(alerts))

    def _scan_file(self, file: File) -> tuple[list[Alert], int]:
        fs = self._filesystem
        data_blocks = fs.allocator.data_blocks(file.extent, file.size)
        overhead = fs.allocator.overhead_blocks(file.extent, file.size)
        alerts: list[Alert] = []
        infos = [fs.device.info(block) for block in data_blocks]

        for block in overhead:
            if not fs.device.info(block).checksum_ok:
                alerts.append(
                    Alert(
                        AlertKind.CORRUPTION,
                        file.path,
                        (block,),
                        "CRC32 inválido no bloco de índice (metadados de alocação)",
                    )
                )
        if file.content_mode is ContentMode.SYNTHETIC:
            return alerts, len(overhead) + len(infos)

        reference = self._monitor.reference(file.inode)
        corrupted = [info.index for info in infos if not info.checksum_ok]
        if corrupted:
            alerts.append(
                Alert(
                    AlertKind.CORRUPTION,
                    file.path,
                    tuple(corrupted),
                    "o CRC32 gravado não confere com os bytes do bloco",
                )
            )
        if reference is None:
            alerts.append(
                Alert(
                    AlertKind.TAMPERING,
                    file.path,
                    tuple(data_blocks),
                    "arquivo com conteúdo, mas sem hash de referência registrado",
                )
            )
        else:
            diverging = tuple(
                info.index
                for position, info in enumerate(infos)
                if info.checksum_ok
                and (
                    position >= len(reference.block_hashes)
                    or sha256(info.data or b"") != reference.block_hashes[position]
                )
            )
            if diverging or len(infos) != len(reference.block_hashes):
                alerts.append(
                    Alert(
                        AlertKind.TAMPERING,
                        file.path,
                        diverging or tuple(data_blocks),
                        "o SHA-256 do bloco difere do registrado na última gravação "
                        "legítima, mas o CRC32 é válido: alteração feita por fora "
                        "do sistema de arquivos",
                    )
                )
        if not corrupted:
            alerts.extend(self._signature_alerts(file, infos))
        return alerts, len(overhead) + len(infos)

    def _signature_alerts(self, file: File, blocks: list[BlockInfo]) -> list[Alert]:
        raw = b"".join(info.data or b"" for info in blocks)
        shift = 0
        content = raw
        if file.encrypted:
            try:
                content = self._keys.decrypt(file.inode, raw)
            except DecryptionFailed:
                return []  # já é uma divergência; o conteúdo não pode ser examinado
            shift = NONCE_SIZE  # o ciphertext do AES-GCM tem o tamanho do texto
        offset = content.find(self._signature)
        if offset == -1:
            return []
        size = self._filesystem.device.block_size
        first = (offset + shift) // size
        last = (offset + shift + len(self._signature) - 1) // size
        hit = tuple(
            blocks[i].index for i in range(first, min(last, len(blocks) - 1) + 1)
        )
        where = "no conteúdo decifrado" if file.encrypted else "no conteúdo"
        return [
            Alert(
                AlertKind.SIGNATURE,
                file.path,
                hit,
                f"assinatura {self._signature.decode()} encontrada {where}, "
                f"no deslocamento {offset}",
            )
        ]
