"""Teste de propriedade: o FS comparado a um modelo de referência mínimo.

Sequências aleatórias (com semente fixa, logo reproduzíveis) de operações
sobre caminhos absolutos são aplicadas ao serviço real e a um modelo
independente: um dicionário ``caminho -> tipo/tamanho`` e uma conta de
blocos livres. O disco é pequeno, para que falta de espaço seja frequente.
A cada passo:

- serviço e modelo concordam sobre sucesso ou o **tipo** exato de erro
  (inclusive ``NoSpace``);
- na alocação contígua, ``FragmentedSpace`` (que depende da posição dos
  arquivos, não modelada) só é aceito quando o modelo confirma que havia
  espaço suficiente no total; a compactação não muda o conteúdo da árvore
  e deixa o espaço livre num único trecho;
- o conteúdo da árvore e a quantidade de blocos livres são os do modelo;
- árvore e disco continuam íntegros (sem dupla alocação, sem bloco órfão,
  bytes válidos coerentes com o tamanho);
- uma operação que falha não altera nada, nem no disco.
"""

import copy
import random
from dataclasses import dataclass

import pytest

from fs_helpers import snapshot
from simulador_so.config import AllocationMethod, FileSystemConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.errors import (
    AlreadyExists,
    CompactionNotApplicable,
    DirectoryBusy,
    DirectoryNotEmpty,
    FragmentedSpace,
    IsDirectory,
    NoSpace,
    NotDirectory,
    NotFound,
    SimulatorError,
)
from simulador_so.domain.events import EventBus
from simulador_so.domain.units import ceil_div
from simulador_so.filesystem.service import FileSystemService

NAMES = ("a", "b", "c")
BLOCK_SIZE = 512
TOTAL_BLOCKS = 8
RESERVED_BLOCKS = 1
MAX_SIZE = 4 * BLOCK_SIZE


def blocks_for(size: int, method: AllocationMethod) -> int:
    """Blocos ocupados: dados, mais 1 de índice na indexada se não vazio."""
    data = ceil_div(size, BLOCK_SIZE)
    return data + (1 if data and method is AllocationMethod.INDEXED else 0)


OPERATIONS = (
    "mkdir",
    "mkdir_p",
    "create",
    "write",
    "read",
    "delete",
    "rmdir",
    "compact",
)


@dataclass
class Entry:
    is_dir: bool
    size: int = 0


class ReferenceModel:
    """Semântica esperada, escrita da forma mais direta possível."""

    def __init__(self, method: AllocationMethod) -> None:
        self.method = method
        self.entries: dict[str, Entry] = {"/": Entry(is_dir=True)}

    def free_blocks(self) -> int:
        used = sum(
            blocks_for(e.size, self.method)
            for e in self.entries.values()
            if not e.is_dir
        )
        return TOTAL_BLOCKS - RESERVED_BLOCKS - used

    @staticmethod
    def parent(path: str) -> str:
        return path.rsplit("/", 1)[0] or "/"

    @staticmethod
    def prefixes(path: str) -> list[str]:
        parts = path.strip("/").split("/")
        return ["/" + "/".join(parts[: i + 1]) for i in range(len(parts))]

    def walk_error(self, path: str, *, include_last: bool) -> type[Exception] | None:
        """Erro ao percorrer o caminho: o primeiro componente ausente ou o
        primeiro arquivo usado como diretório."""
        prefixes = self.prefixes(path) if path != "/" else []
        checked = prefixes if include_last else prefixes[:-1]
        for index, prefix in enumerate(checked):
            entry = self.entries.get(prefix)
            if entry is None:
                return NotFound
            is_last = include_last and index == len(checked) - 1
            if not entry.is_dir and not is_last:
                return NotDirectory
        return None

    def children(self, path: str) -> list[str]:
        return [p for p in self.entries if p != path and self.parent(p) == path]

    def apply(self, operation: str, path: str, size: int) -> type[Exception] | None:
        if operation == "compact":
            if self.method is AllocationMethod.INDEXED:
                return CompactionNotApplicable
            return None
        if operation in ("mkdir", "create"):
            if path == "/" or path in self.entries:
                if error := self.walk_error(path, include_last=False):
                    return error
                return AlreadyExists
            if error := self.walk_error(path, include_last=False):
                return error
            if (
                operation == "create"
                and blocks_for(size, self.method) > self.free_blocks()
            ):
                return NoSpace
            self.entries[path] = Entry(is_dir=operation == "mkdir", size=size)
            return None
        if operation == "mkdir_p":
            for prefix in self.prefixes(path) if path != "/" else []:
                entry = self.entries.get(prefix)
                if entry is None:
                    self.entries[prefix] = Entry(is_dir=True)
                elif not entry.is_dir:
                    return AlreadyExists if prefix == path else NotDirectory
            return None
        if error := self.walk_error(path, include_last=True):
            return error
        entry = self.entries[path]
        if operation in ("write", "read", "delete"):
            if entry.is_dir:
                return IsDirectory
            if operation == "write":
                extra = blocks_for(size, self.method) - blocks_for(
                    entry.size, self.method
                )
                if extra > self.free_blocks():
                    return NoSpace
                entry.size = size
            elif operation == "delete":
                del self.entries[path]
            return None
        assert operation == "rmdir"
        if not entry.is_dir:
            return NotDirectory
        if path == "/":
            return DirectoryBusy
        if self.children(path):
            return DirectoryNotEmpty
        del self.entries[path]
        return None

    def view(self) -> dict[str, tuple[bool, int]]:
        return {
            p: (e.is_dir, 0 if e.is_dir else e.size) for p, e in self.entries.items()
        }


def real_view(fs: FileSystemService) -> dict[str, tuple[bool, int]]:
    view: dict[str, tuple[bool, int]] = {}
    for row in snapshot(fs):
        if row[0] == "block":
            continue
        path, kind = str(row[0]), row[1]
        view[path] = (True, 0) if kind == "dir" else (False, int(row[3]))  # type: ignore[call-overload]
    return view


def run_operation(
    fs: FileSystemService, operation: str, path: str, size: int
) -> type[Exception] | None:
    try:
        if operation == "mkdir":
            fs.mkdir(path)
        elif operation == "mkdir_p":
            fs.mkdir(path, parents=True)
        elif operation == "create":
            fs.create(path, size)
        elif operation == "write":
            fs.write_file(path, b"x" * size)
        elif operation == "read":
            fs.read_file(path)
        elif operation == "delete":
            fs.delete(path)
        elif operation == "rmdir":
            fs.rmdir(path)
        elif operation == "compact":
            fs.compact()
    except SimulatorError as error:
        return type(error)
    return None


def random_path(rng: random.Random) -> str:
    if rng.random() < 0.05:
        return "/"
    depth = rng.randint(1, 3)
    return "/" + "/".join(rng.choice(NAMES) for _ in range(depth))


@pytest.mark.parametrize("method", list(AllocationMethod), ids=lambda m: m.name)
@pytest.mark.parametrize("seed", range(20))
def test_service_matches_reference_model(seed: int, method: AllocationMethod) -> None:
    rng = random.Random(seed)
    clock = SimulationClock()
    config = FileSystemConfig(
        block_size=BLOCK_SIZE,
        total_blocks=TOTAL_BLOCKS,
        reserved_blocks=RESERVED_BLOCKS,
        allocation=method,
    )
    fs = FileSystemService(clock, EventBus(clock), config)
    model = ReferenceModel(method)

    for step in range(300):
        clock.advance(1)
        operation = rng.choice(OPERATIONS)
        path = random_path(rng)
        size = rng.randint(0, MAX_SIZE)
        before = snapshot(fs)

        previous_model = copy.deepcopy(model)
        expected = model.apply(operation, path, size)
        actual = run_operation(fs, operation, path, size)

        context = f"semente {seed}, {method.name}, passo {step}: {operation} {path}"
        if actual is FragmentedSpace and expected is None:
            # Falta de trecho contíguo: só na contígua e só se havia espaço total.
            assert method is AllocationMethod.CONTIGUOUS, context
            assert operation in ("create", "write"), context
            model = previous_model
            expected = FragmentedSpace
        assert actual is expected, context
        if operation == "compact" and actual is None:
            assert len(fs.device.free_runs()) <= 1, context
        if actual is not None:
            assert snapshot(fs) == before, f"falha alterou o estado ({context})"
        assert real_view(fs) == model.view(), context
        assert fs.device.free_count() == model.free_blocks(), context
        assert fs.verify_integrity() == [], context
