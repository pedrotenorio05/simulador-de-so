"""Unidades de medida e sua formatação.

Convenção do projeto: múltiplos de byte são **binários** (base 1024) e usam
os rótulos IEC — ``KiB``, ``MiB``, ``GiB``. Rótulos decimais (``KB``, ``MB``)
são rejeitados na entrada, para que não haja dúvida se 1 KB vale 1000 ou
1024 bytes. Tempo simulado é medido em milissegundos lógicos (``ms``).

Toda formatação de tamanho e tempo exibida ao usuário deve passar por este
módulo.
"""

import re

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)

BYTE = 1
KIB = 1024 * BYTE
MIB = 1024 * KIB
GIB = 1024 * MIB

_UNIT_FACTORS: dict[str, int] = {
    "": BYTE,
    "b": BYTE,
    "byte": BYTE,
    "bytes": BYTE,
    "kib": KIB,
    "mib": MIB,
    "gib": GIB,
}

_DECIMAL_LABELS = {"k", "kb", "m", "mb", "g", "gb"}

_SIZE_PATTERN = re.compile(r"^\s*(\d+)\s*([a-zA-Z]*)\s*$")

# Do maior para o menor: usado para escolher a unidade de exibição.
_DISPLAY_UNITS: tuple[tuple[str, int], ...] = (("GiB", GIB), ("MiB", MIB), ("KiB", KIB))


def ceil_div(numerator: int, denominator: int) -> int:
    """Divisão inteira arredondada para cima.

    Ex.: ``ceil_div(10 * KIB, 4 * KIB) == 3`` (blocos necessários).
    """
    require_non_negative_int(numerator, "numerador")
    require_positive_int(denominator, "denominador")
    return -(-numerator // denominator)


def parse_size(text: str) -> int:
    """Converte um tamanho textual em bytes.

    Aceita um inteiro opcionalmente seguido de ``B``, ``KiB``, ``MiB`` ou
    ``GiB`` (sem diferenciar maiúsculas), com ou sem espaço: ``"4096"``,
    ``"10KiB"``, ``"1 MiB"``.
    """
    match = _SIZE_PATTERN.match(text)
    if match is None:
        raise InvalidArgument(
            f"tamanho inválido: {text!r} (use um inteiro com B, KiB, MiB ou GiB)"
        )
    amount, label = int(match.group(1)), match.group(2).lower()
    if label in _DECIMAL_LABELS:
        raise InvalidArgument(
            f"unidade {match.group(2)!r} é ambígua; o simulador usa unidades "
            "binárias (KiB, MiB, GiB)"
        )
    factor = _UNIT_FACTORS.get(label)
    if factor is None:
        raise InvalidArgument(f"unidade desconhecida: {match.group(2)!r}")
    return amount * factor


def format_bytes(size: int, *, exact: bool = False) -> str:
    """Formata bytes na maior unidade binária que caiba.

    ``format_bytes(12288) == "12 KiB"``; ``format_bytes(1536) == "1,5 KiB"``.
    Com ``exact=True`` acrescenta o valor em bytes quando a unidade escolhida
    não é bytes: ``"12 KiB (12288 B)"``. Decimais usam vírgula (pt-BR).
    """
    require_non_negative_int(size, "tamanho")
    for label, factor in _DISPLAY_UNITS:
        if size >= factor:
            text = f"{_format_amount(size / factor)} {label}"
            return f"{text} ({size} B)" if exact else text
    return f"{size} B"


def format_ms(milliseconds: int) -> str:
    """Formata um instante ou duração do relógio lógico."""
    require_non_negative_int(milliseconds, "tempo")
    return f"{milliseconds} ms"


def _format_amount(value: float) -> str:
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")
