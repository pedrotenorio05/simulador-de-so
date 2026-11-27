"""Log de auditoria de segurança.

Registra quem fez o quê, em qual objeto e com que resultado: logins (com o
motivo real da falha, que o usuário não vê), operações administrativas,
negações de permissão, elevações ao modo núcleo e alertas de integridade.
Nunca registra senhas.
"""

from dataclasses import dataclass
from enum import Enum

from simulador_so.domain.clock import SimulationClock


class AuditOutcome(Enum):
    ALLOWED = "permitido"
    DENIED = "negado"
    ALERT = "alerta"


@dataclass(frozen=True, slots=True)
class AuditEntry:
    sequence: int
    time: int
    actor: str
    action: str
    target: str
    outcome: AuditOutcome
    detail: str = ""


class AuditLog:
    def __init__(self, clock: SimulationClock) -> None:
        self._clock = clock
        self._entries: list[AuditEntry] = []

    def record(
        self,
        actor: str,
        action: str,
        target: str,
        outcome: AuditOutcome,
        detail: str = "",
    ) -> AuditEntry:
        entry = AuditEntry(
            len(self._entries) + 1,
            self._clock.now,
            actor,
            action,
            target,
            outcome,
            detail,
        )
        self._entries.append(entry)
        return entry

    @property
    def entries(self) -> tuple[AuditEntry, ...]:
        return tuple(self._entries)
