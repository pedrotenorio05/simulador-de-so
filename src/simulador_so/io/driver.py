"""Driver de disco: atende a fila uma requisição por vez, no relógio lógico.

Na etapa 2 a fila é atendida em lote (``io_schedule``), sem tempo. Quando
processos esperam pela E/S (etapa 5), é preciso saber **quando** cada
requisição termina. O driver é a única fonte desse instante (§8.2):

- a cada tick, se o disco está livre e há requisições na fila, ele pede ao
  :class:`IOService` a próxima pelo algoritmo configurado (FCFS, SSTF, SCAN
  ou C-SCAN) e calcula a conclusão: ``início + ⌈deslocamento /
  trilhas_por_ms⌉ + transferência``;
- no tick em que esse instante chega, publica ``io/request_completed``.

Há duas outras formas de uma requisição deixar a fila, e o driver as
anuncia do mesmo jeito, para que ninguém espere para sempre:

- ``io_schedule`` atende a fila em lote: as requisições servidas contam como
  concluídas naquele instante;
- ``io_clear`` (ou ``fs_format``) as descarta: concluídas sem sucesso.
"""

from dataclasses import dataclass

from simulador_so.domain.clock import SimulationClock
from simulador_so.domain.events import Event, EventBus
from simulador_so.io.models import DiskRequest
from simulador_so.io.service import EVENT_SOURCE, IOService


@dataclass(frozen=True, slots=True)
class Completion:
    request_id: int
    time: int
    ok: bool
    detail: str


@dataclass(frozen=True, slots=True)
class Dispatch:
    request: DiskRequest
    start: int
    distance: int
    completes_at: int


class DiskDriver:
    def __init__(self, io: IOService, events: EventBus, clock: SimulationClock) -> None:
        self._io = io
        self._clock = clock
        self._events = events
        self._current: Dispatch | None = None
        self._log: list[Dispatch] = []
        self._outside: list[Completion] = []
        events.subscribe(self._on_event)

    @property
    def current(self) -> Dispatch | None:
        return self._current

    @property
    def served(self) -> tuple[Dispatch, ...]:
        return tuple(self._log)

    @property
    def undelivered(self) -> tuple[int, ...]:
        """Requisições já concluídas fora do relógio (lote ou descarte), cuja
        conclusão será entregue no próximo tick."""
        return tuple(c.request_id for c in self._outside)

    def busy(self) -> bool:
        """Há algo a fazer: atendimento em curso, fila ou conclusão a entregar."""
        return (
            self._current is not None or bool(self._io.pending) or bool(self._outside)
        )

    def tick(self, now: int) -> tuple[list[Completion], Dispatch | None]:
        """Conclui o que termina em ``now`` e, com o disco livre, despacha a
        próxima requisição. Devolve as conclusões e o novo despacho."""
        completions = self._outside
        self._outside = []
        if self._current is not None and self._current.completes_at <= now:
            done = self._current
            self._current = None
            completions.append(
                Completion(
                    done.request.id,
                    done.completes_at,
                    True,
                    f"concluída após {done.completes_at - done.start} ms",
                )
            )
            self._announce(completions[-1])
        dispatched = None
        if self._current is None:
            served = self._io.serve_next()
            if served is not None:
                request, distance = served
                dispatched = Dispatch(
                    request, now, distance, now + self._io.service_time(distance)
                )
                self._current = dispatched
                self._log.append(dispatched)
        return completions, dispatched

    def _announce(self, completion: Completion) -> None:
        self._events.publish(
            EVENT_SOURCE,
            "request_completed",
            id=completion.request_id,
            ok=completion.ok,
            time=completion.time,
        )

    def _on_event(self, event: Event) -> None:
        if event.source != EVENT_SOURCE:
            return
        if event.kind == "scheduled":
            ids, ok, detail = (
                event.data.get("requests"),
                True,
                "atendida em lote (io_schedule)",
            )
        elif event.kind == "cleared":
            ids, ok, detail = event.data.get("requests"), False, "descartada da fila"
        else:
            return
        if not isinstance(ids, tuple):
            return
        for request_id in ids:
            if isinstance(request_id, int):
                completion = Completion(request_id, self._clock.now, ok, detail)
                self._outside.append(completion)
                self._announce(completion)
