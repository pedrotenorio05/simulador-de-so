"""Disco simulado: uma sequência de blocos de tamanho fixo.

Cada :class:`DiskBlock` sabe seu papel (livre, metadado, índice ou dado), seu
proprietário (o inode do arquivo) e quantos bytes válidos contém. Os bytes
reais, quando existem, ficam no próprio bloco: o disco é a fonte única do
conteúdo dos arquivos.

O dispositivo valida cada mudança de estado: alocar um bloco ocupado
(**dupla alocação**) ou liberar um bloco livre ou de outro proprietário
(**dupla liberação**) falham com ``AllocationConflict``. Os métodos que
alteram blocos são prefixados com ``_`` e existem apenas para as estratégias
de alocação e o serviço do FS.

Cada bloco com conteúdo guarda também uma soma de verificação **CRC32**,
calculada na gravação, como fazem os discos reais por setor. Ela detecta
corrupção acidental (um bit trocado), mas não adulteração: quem altera os
bytes de propósito pode recalcular o CRC. Para isso existe o hash de
referência da etapa 3 (:mod:`simulador_so.security.integrity`).

Este é o modelo lógico de blocos do sistema de arquivos. Tempo de acesso,
trilhas e movimento de cabeça pertencem à etapa de E/S.
"""

import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum

from simulador_so.config import FileSystemConfig
from simulador_so.domain.errors import AllocationConflict, InvalidArgument


class BlockKind(Enum):
    FREE = "livre"
    METADATA = "metadado"
    INDEX = "índice"
    DATA = "dado"


ALLOCATABLE_KINDS = frozenset({BlockKind.INDEX, BlockKind.DATA})


@dataclass(slots=True)
class DiskBlock:
    index: int
    capacity: int
    kind: BlockKind = BlockKind.FREE
    owner: int | None = None
    used_bytes: int = 0
    data: bytes | None = None
    checksum: int | None = None


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class BlockInfo:
    """Instantâneo somente leitura de um bloco."""

    index: int
    capacity: int
    kind: BlockKind
    owner: int | None
    used_bytes: int
    data: bytes | None
    checksum: int | None = None

    @property
    def checksum_ok(self) -> bool:
        """O CRC32 gravado confere com os bytes? Sem conteúdo, sempre confere."""
        if self.data is None:
            return True
        return self.checksum == crc32(self.data)


class BlockDevice:
    """Disco de blocos com os primeiros ``reserved_blocks`` reservados a metadados."""

    def __init__(self, config: FileSystemConfig) -> None:
        self._block_size = config.block_size
        self._blocks = [
            DiskBlock(index=i, capacity=config.block_size)
            for i in range(config.total_blocks)
        ]
        for block in self._blocks[: config.reserved_blocks]:
            block.kind = BlockKind.METADATA
        self._reserved = config.reserved_blocks

    # --- consultas ---------------------------------------------------------

    @property
    def block_size(self) -> int:
        return self._block_size

    @property
    def total_blocks(self) -> int:
        return len(self._blocks)

    @property
    def reserved_blocks(self) -> int:
        return self._reserved

    @property
    def capacity_bytes(self) -> int:
        return self._block_size * len(self._blocks)

    def info(self, index: int) -> BlockInfo:
        block = self._get(index)
        return BlockInfo(
            index=block.index,
            capacity=block.capacity,
            kind=block.kind,
            owner=block.owner,
            used_bytes=block.used_bytes,
            data=block.data,
            checksum=block.checksum,
        )

    def blocks(self) -> Iterator[BlockInfo]:
        for index in range(len(self._blocks)):
            yield self.info(index)

    def free_count(self) -> int:
        return sum(1 for block in self._blocks if block.kind is BlockKind.FREE)

    def lowest_free(self, count: int) -> list[int]:
        """Os ``count`` blocos livres de menor índice (política determinística)."""
        found = [b.index for b in self._blocks if b.kind is BlockKind.FREE][:count]
        if len(found) < count:
            raise AllocationConflict(
                f"pedidos {count} blocos livres, mas só há {len(found)}"
            )
        return found

    def free_runs(self) -> list[tuple[int, int]]:
        """Trechos livres contíguos, como ``(início, comprimento)``, em ordem."""
        runs: list[tuple[int, int]] = []
        start: int | None = None
        for block in self._blocks:
            if block.kind is BlockKind.FREE:
                start = block.index if start is None else start
            elif start is not None:
                runs.append((start, block.index - start))
                start = None
        if start is not None:
            runs.append((start, len(self._blocks) - start))
        return runs

    def read(self, index: int) -> bytes | None:
        return self._get(index).data

    # --- alterações (uso interno do FS) -------------------------------------

    def _claim(self, index: int, kind: BlockKind, owner: int) -> None:
        """Marca um bloco livre como pertencente a ``owner``."""
        if kind not in ALLOCATABLE_KINDS:
            raise ValueError(f"tipo de bloco não alocável: {kind}")
        block = self._get(index)
        if block.kind is not BlockKind.FREE:
            raise AllocationConflict(
                f"dupla alocação: bloco {index} já está ocupado "
                f"({block.kind.value}, inode {block.owner})"
            )
        block.kind, block.owner, block.used_bytes, block.data = kind, owner, 0, None
        block.checksum = None

    def _release(self, index: int, owner: int) -> None:
        """Devolve ao espaço livre um bloco de ``owner``, apagando seu conteúdo."""
        block = self._get(index)
        if block.kind is BlockKind.FREE:
            raise AllocationConflict(f"dupla liberação: bloco {index} já está livre")
        if block.kind is BlockKind.METADATA:
            raise AllocationConflict(f"bloco {index} é reservado a metadados")
        if block.owner != owner:
            raise AllocationConflict(
                f"bloco {index} pertence ao inode {block.owner}, não ao {owner}"
            )
        block.kind, block.owner, block.used_bytes, block.data = (
            BlockKind.FREE,
            None,
            0,
            None,
        )
        block.checksum = None

    def _move(self, source: int, target: int) -> None:
        """Move um bloco ocupado para um bloco livre, com dono e conteúdo.

        O bloco de origem fica livre. Usado pela compactação.
        """
        origin, destination = self._get(source), self._get(target)
        if origin.kind not in ALLOCATABLE_KINDS:
            raise AllocationConflict(f"bloco {source} não está alocado a um arquivo")
        if destination.kind is not BlockKind.FREE:
            raise AllocationConflict(f"destino {target} da movimentação está ocupado")
        destination.kind, destination.owner = origin.kind, origin.owner
        destination.used_bytes, destination.data = origin.used_bytes, origin.data
        destination.checksum = origin.checksum  # move o bloco como está, sem "reparar"
        origin.kind, origin.owner, origin.used_bytes, origin.data = (
            BlockKind.FREE,
            None,
            0,
            None,
        )
        origin.checksum = None

    def _store(
        self,
        index: int,
        owner: int,
        used_bytes: int,
        data: bytes | None,
        *,
        checksum: int | None = None,
    ) -> None:
        """Grava o conteúdo de um bloco já alocado a ``owner``.

        ``data=None`` registra apenas quantos bytes são válidos (arquivo
        sintético); com bytes, ``used_bytes`` precisa coincidir com eles. O
        CRC32 é calculado sobre os bytes, a menos que ``checksum`` traga o
        valor original de um bloco copiado (assim uma cópia não "conserta" um
        bloco corrompido).
        """
        block = self._get(index)
        if block.kind not in ALLOCATABLE_KINDS or block.owner != owner:
            raise AllocationConflict(f"bloco {index} não pertence ao inode {owner}")
        if not 0 <= used_bytes <= block.capacity:
            raise ValueError(f"bytes usados fora da capacidade do bloco {index}")
        if data is not None and len(data) != used_bytes:
            raise ValueError("bytes usados devem coincidir com os dados gravados")
        block.used_bytes, block.data = used_bytes, data
        if data is None:
            block.checksum = None
        else:
            block.checksum = crc32(data) if checksum is None else checksum

    def _flip_bit(self, index: int, offset: int) -> None:
        """Inverte o bit menos significativo de um byte **sem** atualizar o CRC.

        Simula corrupção acidental (desgaste da mídia, erro de transmissão).
        """
        block = self._content_block(index, offset, 1)
        assert block.data is not None
        corrupted = bytearray(block.data)
        corrupted[offset] ^= 0x01
        block.data = bytes(corrupted)

    def _overwrite(self, index: int, offset: int, data: bytes) -> None:
        """Sobrescreve bytes e **recalcula** o CRC: adulteração deliberada."""
        block = self._content_block(index, offset, len(data))
        assert block.data is not None
        block.data = block.data[:offset] + data + block.data[offset + len(data) :]
        block.checksum = crc32(block.data)

    def _content_block(self, index: int, offset: int, length: int) -> DiskBlock:
        block = self._get(index)
        if block.kind is not BlockKind.DATA or block.data is None:
            raise InvalidArgument(
                f"bloco {index} não é um bloco de dados com conteúdo armazenado"
            )
        if length < 1 or offset < 0 or offset + length > len(block.data):
            raise InvalidArgument(
                f"trecho fora dos {len(block.data)} bytes válidos do bloco {index}"
            )
        return block

    def _get(self, index: int) -> DiskBlock:
        if isinstance(index, bool) or not isinstance(index, int):
            raise InvalidArgument(f"índice de bloco inválido: {index!r}")
        if not 0 <= index < len(self._blocks):
            raise InvalidArgument(
                f"bloco {index} fora do disco (0 a {len(self._blocks) - 1})"
            )
        return self._blocks[index]
