"""Relógio lógico compartilhado pelas simulações temporais.

O tempo simulado nunca vem do relógio do sistema nem de ``sleep()``: ele só
avança quando a simulação o faz avançar explicitamente. Isso torna testes
rápidos e execuções reproduzíveis. A unidade é o milissegundo lógico.
"""

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.validation import require_non_negative_int


class SimulationClock:
    """Relógio monotônico em milissegundos lógicos."""

    __slots__ = ("_now",)

    def __init__(self, start: int = 0) -> None:
        self._now = require_non_negative_int(start, "instante inicial")

    @property
    def now(self) -> int:
        """Instante atual, em ms lógicos."""
        return self._now

    def advance(self, delta: int) -> int:
        """Avança ``delta`` ms e devolve o novo instante."""
        self._now += require_non_negative_int(delta, "incremento do relógio")
        return self._now

    def advance_to(self, instant: int) -> int:
        """Avança até ``instant``; o relógio nunca volta no tempo."""
        target = require_non_negative_int(instant, "instante")
        if target < self._now:
            raise InvalidArgument(
                f"o relógio não volta no tempo (atual: {self._now} ms, "
                f"pedido: {target} ms)"
            )
        self._now = target
        return self._now

    def __repr__(self) -> str:
        return f"SimulationClock(now={self._now})"
