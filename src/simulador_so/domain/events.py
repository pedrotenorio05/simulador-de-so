"""Eventos de domínio e barramento de publicação.

Subsistemas publicam eventos (ex.: ``fs/file_created``) sem conhecer quem os
consome. Isso permite, por exemplo, que a E/S observe gravações do sistema
de arquivos sem que o FS dependa de um escalonador específico, e que
relatórios e testes inspecionem o histórico.

O histórico é mantido inteiro em memória: adequado a um simulador didático,
não a execuções longas.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from simulador_so.domain.clock import SimulationClock


@dataclass(frozen=True, slots=True, eq=True)
class Event:
    """Fato ocorrido em um subsistema, carimbado com o relógio lógico."""

    sequence: int
    time: int
    source: str
    kind: str
    data: Mapping[str, object]

    @property
    def name(self) -> str:
        """Identificador ``origem/tipo``, ex.: ``fs/file_created``."""
        return f"{self.source}/{self.kind}"


EventHandler = Callable[[Event], None]


class EventBus:
    """Registra eventos em ordem e notifica os assinantes."""

    def __init__(self, clock: SimulationClock) -> None:
        self._clock = clock
        self._history: list[Event] = []
        self._handlers: list[EventHandler] = []

    def publish(self, source: str, kind: str, **data: object) -> Event:
        """Cria, registra e entrega um evento a todos os assinantes."""
        event = Event(
            sequence=len(self._history) + 1,
            time=self._clock.now,
            source=source,
            kind=kind,
            data=MappingProxyType(dict(data)),
        )
        self._history.append(event)
        for handler in tuple(self._handlers):
            handler(event)
        return event

    def subscribe(self, handler: EventHandler) -> Callable[[], None]:
        """Assina eventos futuros; devolve uma função que cancela a assinatura."""
        self._handlers.append(handler)

        def unsubscribe() -> None:
            if handler in self._handlers:
                self._handlers.remove(handler)

        return unsubscribe

    @property
    def history(self) -> tuple[Event, ...]:
        """Todos os eventos publicados, na ordem de publicação."""
        return tuple(self._history)

    def __len__(self) -> int:
        return len(self._history)
