"""Laboratório de armazenamento: o arranjo RAID e o SSD da sessão.

RAID e SSD são dispositivos independentes, criados sob demanda para
experimentos. Cada um mapeia as próprias requisições lógicas para as
unidades físicas (membros do arranjo, páginas da flash). O sistema de
arquivos continua sobre o disco de blocos das etapas anteriores.

Este serviço só guarda os dispositivos e publica eventos ``storage/...``;
as regras ficam em :mod:`simulador_so.io.raid` e :mod:`simulador_so.io.ssd`.
"""

from simulador_so.domain.errors import StorageError
from simulador_so.domain.events import EventBus
from simulador_so.io.raid import ArrayState, RaidArray, RaidLevel, RaidResult
from simulador_so.io.ssd import Ssd, SsdRead, SsdWrite, WearPolicy

EVENT_SOURCE = "storage"


class StorageLab:
    def __init__(self, events: EventBus) -> None:
        self._events = events
        self._raid: RaidArray | None = None
        self._ssd: Ssd | None = None

    # --- RAID ---------------------------------------------------------------------

    @property
    def raid(self) -> RaidArray:
        if self._raid is None:
            raise StorageError("nenhum arranjo RAID criado (use raid_create)")
        return self._raid

    def create_raid(
        self, level: RaidLevel, disks: int, rows: int, unit_size: int
    ) -> RaidArray:
        self._raid = RaidArray(level, disks, rows, unit_size)
        self._publish(
            "raid_created",
            level=level.value,
            disks=disks,
            rows=rows,
            unit_size=unit_size,
        )
        return self._raid

    def raid_write(self, block: int, data: bytes) -> RaidResult:
        result = self.raid.write(block, data)
        self._publish("raid_written", block=block, physical=len(result.physical))
        return result

    def raid_read(self, block: int) -> RaidResult:
        result = self.raid.read(block)
        self._publish("raid_read", block=block, reconstructed=result.reconstructed)
        return result

    def raid_fail(self, disk: int) -> ArrayState:
        state = self.raid.fail(disk)
        self._publish("raid_disk_failed", disk=disk, state=state.value)
        return state

    def raid_rebuild(self, disk: int) -> int:
        rows = self.raid.rebuild(disk)
        self._publish("raid_rebuilt", disk=disk, rows=rows)
        return rows

    # --- SSD ----------------------------------------------------------------------

    @property
    def ssd(self) -> Ssd:
        if self._ssd is None:
            raise StorageError("nenhum SSD criado (use ssd_create)")
        return self._ssd

    def create_ssd(
        self,
        blocks: int,
        pages_per_block: int,
        page_size: int,
        policy: WearPolicy,
        *,
        threshold: int,
        endurance: int,
    ) -> Ssd:
        self._ssd = Ssd(
            blocks,
            pages_per_block,
            page_size,
            policy,
            threshold=threshold,
            endurance=endurance,
        )
        self._publish("ssd_created", blocks=blocks, policy=policy.value)
        return self._ssd

    def ssd_write(self, lpns: list[int], data: bytes | None = None) -> list[SsdWrite]:
        ssd = self.ssd
        for lpn in lpns:  # valida tudo antes de gravar a primeira página
            ssd.validate_lpn(lpn)
        results = [ssd.write(lpn, data) for lpn in lpns]
        self._publish(
            "ssd_written",
            pages=len(results),
            collections=sum(1 for r in results if r.collection is not None),
        )
        return results

    def ssd_read(self, lpn: int) -> SsdRead:
        return self.ssd.read(lpn)

    def _publish(self, kind: str, **data: object) -> None:
        self._events.publish(EVENT_SOURCE, kind, **data)
