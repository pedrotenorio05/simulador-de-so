"""Arranjos RAID 0, 1 e 5 sobre discos físicos simulados.

Cada membro é uma sequência de **unidades** (blocos físicos) de tamanho fixo;
a linha ``r`` de todos os membros forma a **faixa** (*stripe*) ``r``. Um
bloco lógico do arranjo é mapeado para uma ou mais unidades físicas:

- **RAID 0 (striping):** bloco ``L`` → disco ``L mod n``, faixa ``L div n``.
  Capacidade: ``n × linhas``. Sem redundância: a falha de **um** membro
  compromete o conjunto inteiro, porque os arquivos ficam espalhados por
  todos os discos.
- **RAID 1 (espelhamento):** bloco ``L`` → faixa ``L`` em **todos** os
  discos. Capacidade: ``linhas``. A gravação atualiza todas as cópias ativas;
  a leitura usa a cópia ativa de menor número. Tolera a falha de todos os
  membros menos um.
- **RAID 5 (striping com paridade distribuída):** cada faixa tem ``n − 1``
  unidades de dados e 1 de paridade. A paridade da faixa ``s`` fica no disco
  ``n − 1 − (s mod n)`` — ela gira entre os discos, faixa a faixa, para não
  concentrar as gravações de paridade num disco só (o gargalo do RAID 4). Os
  dados da faixa ocupam os outros discos, em ordem crescente. O bloco ``L``
  está na faixa ``L div (n − 1)``, posição ``L mod (n − 1)``. Capacidade:
  ``(n − 1) × linhas``; exige ao menos 3 discos e tolera **uma** falha.

Paridade: XOR byte a byte das unidades de dados da faixa. Com um membro
perdido, qualquer unidade da faixa é o XOR das demais. Com dois membros
perdidos, não há como reconstruir: o arranjo fica **falho** e toda leitura ou
gravação é recusada explicitamente.

Gravações no RAID 5 em estado normal usam *read-modify-write*: lê o dado e a
paridade antigos, calcula ``paridade_nova = paridade ⊕ dado_antigo ⊕
dado_novo`` e grava os dois — 4 operações físicas por gravação lógica, a
"penalidade de gravação pequena".

Simplificações: um membro que falha perde todo o conteúdo; a reconstrução
grava num disco novo; não há cache, nem proteção contra queda de energia no
meio de uma gravação (o *write hole*).
"""

from dataclasses import dataclass
from enum import Enum

from simulador_so.domain.errors import (
    DataUnavailable,
    InvalidArgument,
    RebuildNotPossible,
    StorageError,
)
from simulador_so.domain.validation import require_positive_int
from simulador_so.io.models import Operation

MAX_UNIT_SIZE = 4096
MAX_DISKS = 16
MAX_ROWS = 4096


class RaidLevel(Enum):
    RAID0 = "RAID 0"
    RAID1 = "RAID 1"
    RAID5 = "RAID 5"

    @property
    def min_disks(self) -> int:
        return 3 if self is RaidLevel.RAID5 else 2

    @classmethod
    def parse(cls, text: str) -> "RaidLevel":
        normalized = text.strip().upper().replace("RAID", "").replace(" ", "")
        for level in cls:
            if level.value.endswith(f" {normalized}"):
                return level
        raise InvalidArgument(
            f"nível de RAID não suportado: {text!r} (opções: 0, 1, 5)"
        )


class DiskState(Enum):
    ACTIVE = "ativo"
    FAILED = "falho"
    REBUILDING = "em reconstrução"


class ArrayState(Enum):
    OPTIMAL = "ótimo"
    DEGRADED = "degradado"
    REBUILDING = "em reconstrução"
    FAILED = "falho"


class UnitRole(Enum):
    DATA = "dado"
    PARITY = "paridade"
    MIRROR = "espelho"


@dataclass(frozen=True, slots=True)
class PhysicalOp:
    """Uma leitura ou gravação numa unidade de um membro."""

    operation: Operation
    disk: int
    row: int
    role: UnitRole


@dataclass(frozen=True, slots=True)
class RaidResult:
    """Resultado de uma operação lógica: dados lidos e operações físicas."""

    block: int
    data: bytes | None
    physical: tuple[PhysicalOp, ...]
    reconstructed: bool = False


@dataclass(frozen=True, slots=True)
class LayoutCell:
    role: UnitRole
    logical: int | None


class _Member:
    __slots__ = ("reads", "state", "units", "writes")

    def __init__(self, rows: int, unit_size: int) -> None:
        self.units = [bytes(unit_size) for _ in range(rows)]
        self.state = DiskState.ACTIVE
        self.reads = 0
        self.writes = 0


def xor(*chunks: bytes) -> bytes:
    """XOR byte a byte de unidades de mesmo tamanho."""
    if not chunks:
        raise ValueError("xor de nenhuma unidade")
    result = bytearray(chunks[0])
    for chunk in chunks[1:]:
        for index, byte in enumerate(chunk):
            result[index] ^= byte
    return bytes(result)


class RaidArray:
    """Arranjo RAID com ``disks`` membros de ``rows`` unidades de ``unit_size`` B."""

    def __init__(self, level: RaidLevel, disks: int, rows: int, unit_size: int) -> None:
        require_positive_int(disks, "número de discos")
        require_positive_int(rows, "unidades por disco")
        require_positive_int(unit_size, "tamanho da unidade")
        if disks < level.min_disks:
            raise InvalidArgument(
                f"{level.value} exige ao menos {level.min_disks} discos "
                f"(pedidos: {disks})"
            )
        if disks > MAX_DISKS or rows > MAX_ROWS or unit_size > MAX_UNIT_SIZE:
            raise InvalidArgument(
                f"arranjo grande demais (máximo: {MAX_DISKS} discos, {MAX_ROWS} "
                f"unidades por disco, unidades de {MAX_UNIT_SIZE} B)"
            )
        self._level = level
        self._rows = rows
        self._unit_size = unit_size
        self._members = [_Member(rows, unit_size) for _ in range(disks)]
        self._rebuilding: int | None = None
        self._rebuild_row = 0

    # --- geometria e mapeamento -----------------------------------------------

    @property
    def level(self) -> RaidLevel:
        return self._level

    @property
    def disks(self) -> int:
        return len(self._members)

    @property
    def rows(self) -> int:
        return self._rows

    @property
    def unit_size(self) -> int:
        return self._unit_size

    @property
    def capacity_blocks(self) -> int:
        if self._level is RaidLevel.RAID0:
            return self.disks * self._rows
        if self._level is RaidLevel.RAID1:
            return self._rows
        return (self.disks - 1) * self._rows

    def parity_disk(self, row: int) -> int:
        """Disco que guarda a paridade da faixa ``row`` (RAID 5)."""
        return self.disks - 1 - row % self.disks

    def data_disks(self, row: int) -> list[int]:
        if self._level is not RaidLevel.RAID5:
            return list(range(self.disks))
        parity = self.parity_disk(row)
        return [disk for disk in range(self.disks) if disk != parity]

    def locate(self, block: int) -> tuple[int, int]:
        """(disco, faixa) onde o bloco lógico fica (no RAID 1, a primeira cópia)."""
        self._validate_block(block)
        if self._level is RaidLevel.RAID0:
            return block % self.disks, block // self.disks
        if self._level is RaidLevel.RAID1:
            return 0, block
        row, position = divmod(block, self.disks - 1)
        return self.data_disks(row)[position], row

    def layout(self) -> list[list[LayoutCell]]:
        """Papel de cada unidade, faixa por faixa (linhas × discos)."""
        grid: list[list[LayoutCell]] = []
        for row in range(self._rows):
            cells: list[LayoutCell] = []
            for disk in range(self.disks):
                if self._level is RaidLevel.RAID0:
                    cells.append(LayoutCell(UnitRole.DATA, row * self.disks + disk))
                elif self._level is RaidLevel.RAID1:
                    role = UnitRole.DATA if disk == 0 else UnitRole.MIRROR
                    cells.append(LayoutCell(role, row))
                elif disk == self.parity_disk(row):
                    cells.append(LayoutCell(UnitRole.PARITY, None))
                else:
                    position = self.data_disks(row).index(disk)
                    cells.append(
                        LayoutCell(UnitRole.DATA, row * (self.disks - 1) + position)
                    )
            grid.append(cells)
        return grid

    # --- estado -----------------------------------------------------------------

    def disk_state(self, disk: int) -> DiskState:
        return self._member(disk).state

    def disk_counters(self, disk: int) -> tuple[int, int]:
        member = self._member(disk)
        return member.reads, member.writes

    def unit(self, disk: int, row: int) -> bytes:
        """Conteúdo bruto de uma unidade física (para inspeção)."""
        self._validate_row(row)
        return self._member(disk).units[row]

    @property
    def state(self) -> ArrayState:
        unavailable = [d for d in range(self.disks) if not self._active(d)]
        if not unavailable:
            return ArrayState.OPTIMAL
        if self._level is RaidLevel.RAID0:
            return ArrayState.FAILED
        if self._level is RaidLevel.RAID1:
            if len(unavailable) == self.disks:
                return ArrayState.FAILED
        elif len(unavailable) >= 2:
            return ArrayState.FAILED
        if self._rebuilding is not None:
            return ArrayState.REBUILDING
        return ArrayState.DEGRADED

    @property
    def rebuild_progress(self) -> tuple[int, int] | None:
        if self._rebuilding is None:
            return None
        return self._rebuild_row, self._rows

    # --- leitura e gravação -------------------------------------------------------

    def read(self, block: int) -> RaidResult:
        self._ensure_io(block)
        if self._level is RaidLevel.RAID0:
            disk, row = self.locate(block)
            return RaidResult(
                block,
                self._read(disk, row, UnitRole.DATA)[0],
                (PhysicalOp(Operation.READ, disk, row, UnitRole.DATA),),
            )
        if self._level is RaidLevel.RAID1:
            disk = next(d for d in range(self.disks) if self._active(d))
            role = UnitRole.DATA if disk == 0 else UnitRole.MIRROR
            data, op = self._read(disk, block, role)
            return RaidResult(block, data, (op,))
        disk, row = self.locate(block)
        if self._active(disk):
            data, op = self._read(disk, row, UnitRole.DATA)
            return RaidResult(block, data, (op,))
        # Disco do dado falhou: XOR de todas as outras unidades da faixa.
        chunks, ops = [], []
        for other in range(self.disks):
            if other != disk:
                chunk, op = self._read(other, row, self._role(other, row))
                chunks.append(chunk)
                ops.append(op)
        return RaidResult(block, xor(*chunks), tuple(ops), reconstructed=True)

    def write(self, block: int, data: bytes) -> RaidResult:
        self._ensure_io(block)
        unit = self._pad(data)
        if self._level is RaidLevel.RAID0:
            disk, row = self.locate(block)
            return RaidResult(
                block, None, (self._write(disk, row, unit, UnitRole.DATA),)
            )
        if self._level is RaidLevel.RAID1:
            ops = tuple(
                self._write(
                    d, block, unit, UnitRole.DATA if d == 0 else UnitRole.MIRROR
                )
                for d in range(self.disks)
                if self._active(d)
            )
            return RaidResult(block, None, ops)
        return self._write_raid5(block, unit)

    def _write_raid5(self, block: int, unit: bytes) -> RaidResult:
        disk, row = self.locate(block)
        parity = self.parity_disk(row)
        ops: list[PhysicalOp] = []
        if self._active(disk) and self._active(parity):
            # read-modify-write: 2 leituras + 2 gravações
            old_data, op1 = self._read(disk, row, UnitRole.DATA)
            old_parity, op2 = self._read(parity, row, UnitRole.PARITY)
            ops += [op1, op2]
            new_parity = xor(old_parity, old_data, unit)
            ops.append(self._write(disk, row, unit, UnitRole.DATA))
            ops.append(self._write(parity, row, new_parity, UnitRole.PARITY))
        elif self._active(parity):
            # disco do dado falhou: a paridade passa a representar o dado novo
            others = []
            for other in self.data_disks(row):
                if other != disk:
                    chunk, op = self._read(other, row, UnitRole.DATA)
                    others.append(chunk)
                    ops.append(op)
            ops.append(self._write(parity, row, xor(unit, *others), UnitRole.PARITY))
        else:
            # disco da paridade falhou: grava só o dado
            ops.append(self._write(disk, row, unit, UnitRole.DATA))
        return RaidResult(block, None, tuple(ops))

    # --- falha e reconstrução ---------------------------------------------------

    def fail(self, disk: int) -> ArrayState:
        """Simula a falha de um membro: ele para de responder e perde o conteúdo."""
        member = self._member(disk)
        if member.state is DiskState.FAILED:
            raise InvalidArgument(f"disco {disk} já está falho")
        if self._rebuilding == disk:
            self._rebuilding = None
        member.state = DiskState.FAILED
        member.units = [bytes(self._unit_size) for _ in range(self._rows)]
        return self.state

    def start_rebuild(self, disk: int) -> None:
        """Substitui um membro falho por um disco novo e começa a reconstruí-lo."""
        member = self._member(disk)
        if member.state is not DiskState.FAILED:
            raise RebuildNotPossible(f"disco {disk} não está falho")
        if self._rebuilding is not None:
            raise RebuildNotPossible(
                f"já há uma reconstrução em andamento (disco {self._rebuilding})"
            )
        if self._level is RaidLevel.RAID0:
            raise RebuildNotPossible(
                "RAID 0 não tem redundância: o conteúdo do disco foi perdido e não "
                "pode ser reconstruído"
            )
        if self.state is ArrayState.FAILED:
            raise RebuildNotPossible(
                "o arranjo está falho: não há membros suficientes para reconstruir"
            )
        member.state = DiskState.REBUILDING
        self._rebuilding, self._rebuild_row = disk, 0

    def rebuild_step(self) -> bool:
        """Reconstrói a próxima faixa; devolve ``True`` quando termina."""
        if self._rebuilding is None:
            raise RebuildNotPossible("não há reconstrução em andamento")
        disk, row = self._rebuilding, self._rebuild_row
        if self.state is ArrayState.FAILED:
            raise DataUnavailable(
                f"reconstrução do disco {disk} interrompida na faixa {row}: outro "
                "membro falhou e os dados não podem mais ser recuperados"
            )
        sources = [d for d in range(self.disks) if d != disk and self._active(d)]
        if self._level is RaidLevel.RAID1:
            content, _ = self._read(sources[0], row, UnitRole.MIRROR)
        else:
            content = xor(*(self._read(d, row, self._role(d, row))[0] for d in sources))
        member = self._members[disk]
        member.units[row] = content
        member.writes += 1
        self._rebuild_row += 1
        if self._rebuild_row == self._rows:
            member.state = DiskState.ACTIVE
            self._rebuilding = None
            return True
        return False

    def rebuild(self, disk: int) -> int:
        """Reconstrói o disco inteiro; devolve quantas faixas foram refeitas."""
        self.start_rebuild(disk)
        while not self.rebuild_step():
            pass
        return self._rows

    def scrub(self) -> list[str]:
        """Confere a redundância dos membros ativos; lista as faixas incoerentes."""
        problems: list[str] = []
        active = [d for d in range(self.disks) if self._active(d)]
        for row in range(self._rows):
            if self._level is RaidLevel.RAID1:
                copies = {self._members[d].units[row] for d in active}
                if len(copies) > 1:
                    problems.append(f"faixa {row}: cópias diferentes entre os espelhos")
            elif (
                self._level is RaidLevel.RAID5
                and len(active) == self.disks
                and any(xor(*(self._members[d].units[row] for d in active)))
            ):
                problems.append(f"faixa {row}: paridade não confere")
        return problems

    # --- auxiliares ---------------------------------------------------------------

    def _member(self, disk: int) -> _Member:
        if isinstance(disk, bool) or not isinstance(disk, int):
            raise InvalidArgument(f"disco inválido: {disk!r}")
        if not 0 <= disk < self.disks:
            raise InvalidArgument(f"disco {disk} não existe (0 a {self.disks - 1})")
        return self._members[disk]

    def _active(self, disk: int) -> bool:
        return self._members[disk].state is DiskState.ACTIVE

    def _role(self, disk: int, row: int) -> UnitRole:
        if self._level is RaidLevel.RAID5 and disk == self.parity_disk(row):
            return UnitRole.PARITY
        return UnitRole.DATA

    def _validate_block(self, block: int) -> None:
        if isinstance(block, bool) or not isinstance(block, int):
            raise InvalidArgument(f"bloco inválido: {block!r}")
        if not 0 <= block < self.capacity_blocks:
            raise InvalidArgument(
                f"bloco {block} fora do arranjo (0 a {self.capacity_blocks - 1})"
            )

    def _validate_row(self, row: int) -> None:
        if not 0 <= row < self._rows:
            raise InvalidArgument(f"faixa {row} não existe (0 a {self._rows - 1})")

    def _ensure_io(self, block: int) -> None:
        self._validate_block(block)
        if self._rebuilding is not None:
            raise StorageError(
                f"reconstrução do disco {self._rebuilding} em andamento: conclua-a "
                "antes de ler ou gravar"
            )
        if self.state is ArrayState.FAILED:
            failed = [d for d in range(self.disks) if not self._active(d)]
            which = (
                f"disco {failed[0]} indisponível"
                if len(failed) == 1
                else f"discos {', '.join(map(str, failed))} indisponíveis"
            )
            raise DataUnavailable(
                f"{self._level.value} falho ({which}): os dados não podem ser "
                "lidos nem gravados"
            )

    def _pad(self, data: bytes) -> bytes:
        if len(data) > self._unit_size:
            raise InvalidArgument(
                f"dados de {len(data)} B não cabem num bloco de {self._unit_size} B"
            )
        return data.ljust(self._unit_size, b"\0")

    def _read(self, disk: int, row: int, role: UnitRole) -> tuple[bytes, PhysicalOp]:
        member = self._members[disk]
        member.reads += 1
        return member.units[row], PhysicalOp(Operation.READ, disk, row, role)

    def _write(self, disk: int, row: int, unit: bytes, role: UnitRole) -> PhysicalOp:
        member = self._members[disk]
        member.units[row] = unit
        member.writes += 1
        return PhysicalOp(Operation.WRITE, disk, row, role)
