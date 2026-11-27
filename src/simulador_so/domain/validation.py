"""Validações reutilizáveis de argumentos.

Concentrar estas checagens evita mensagens divergentes entre subsistemas e
garante que operações validem a entrada *antes* de alterar qualquer estado.
"""

from simulador_so.domain.errors import InvalidArgument


def require_int(value: object, name: str) -> int:
    """Exige um ``int`` de verdade (``bool`` é rejeitado)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidArgument(
            f"{name} deve ser um número inteiro (recebido: {value!r})"
        )
    return value


def require_non_negative_int(value: object, name: str) -> int:
    """Exige um inteiro maior ou igual a zero."""
    number = require_int(value, name)
    if number < 0:
        raise InvalidArgument(f"{name} não pode ser negativo (recebido: {number})")
    return number


def require_positive_int(value: object, name: str) -> int:
    """Exige um inteiro estritamente positivo."""
    number = require_int(value, name)
    if number <= 0:
        raise InvalidArgument(f"{name} deve ser maior que zero (recebido: {number})")
    return number
