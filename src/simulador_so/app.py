"""Composição da aplicação e injeção de dependências.

:class:`Simulator` é o contexto único da execução: reúne a configuração, o
relógio lógico, o gerador pseudoaleatório e o barramento de eventos — e, à
medida que as etapas forem implementadas, os serviços de cada subsistema.
É a única fonte de verdade do estado simulado; nenhum módulo deve manter
cópias paralelas desse estado.

Relógio e gerador são injetáveis para que testes controlem o tempo e a
aleatoriedade.
"""

import random
from dataclasses import dataclass

from simulador_so.config import FileSystemConfig, SimulatorConfig
from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.events import EventBus
from simulador_so.filesystem.service import FileSystemService
from simulador_so.io.service import BlockDeviceInfo, IOService
from simulador_so.io.storage import StorageLab
from simulador_so.session import Session


@dataclass(slots=True)
class Simulator:
    """Contexto da aplicação: estado compartilhado e serviços."""

    config: SimulatorConfig
    clock: SimulationClock
    rng: random.Random
    events: EventBus
    filesystem: FileSystemService
    io: IOService
    storage: StorageLab
    session: Session

    def format_filesystem(self, config: FileSystemConfig) -> None:
        """Recria o FS vazio com nova geometria e devolve a sessão à raiz."""
        self.filesystem.format(config)
        self.session.reset()


def build_simulator(
    config: SimulatorConfig | None = None,
    *,
    clock: SimulationClock | None = None,
    rng: random.Random | None = None,
) -> Simulator:
    """Monta um simulador com estado inicial conhecido.

    Sem argumentos, usa a configuração padrão, relógio em 0 ms, um gerador
    semeado com ``config.seed``, um sistema de arquivos vazio (só ``/``) sobre
    o disco descrito por ``config.filesystem`` e o serviço de E/S, que
    observa o FS pelos eventos.
    """
    config = config if config is not None else SimulatorConfig()
    clock = clock if clock is not None else SimulationClock()
    rng = rng if rng is not None else random.Random(config.seed)
    events = EventBus(clock)
    filesystem = FileSystemService(clock, events, config.filesystem)

    def block_device() -> BlockDeviceInfo:
        device = filesystem.device
        return BlockDeviceInfo(device.total_blocks, device.block_size)

    return Simulator(
        config=config,
        clock=clock,
        rng=rng,
        events=events,
        filesystem=filesystem,
        io=IOService(clock, events, config.io, block_device),
        storage=StorageLab(events),
        session=Session(filesystem),
    )
