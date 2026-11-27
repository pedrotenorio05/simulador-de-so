import pytest

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.units import (
    GIB,
    KIB,
    MIB,
    ceil_div,
    format_bytes,
    format_ms,
    parse_size,
)


def test_binary_multiples() -> None:
    assert KIB == 1024
    assert MIB == 1024 * 1024
    assert GIB == 1024 * MIB


@pytest.mark.parametrize(
    ("numerator", "denominator", "expected"),
    [
        (0, 4096, 0),
        (1, 4096, 1),
        (4096, 4096, 1),
        (4097, 4096, 2),
        (10 * KIB, 4 * KIB, 3),  # exemplo do guia: 10 KiB em blocos de 4 KiB
    ],
)
def test_ceil_div(numerator: int, denominator: int, expected: int) -> None:
    assert ceil_div(numerator, denominator) == expected


@pytest.mark.parametrize(("numerator", "denominator"), [(-1, 4), (4, 0), (4, -2)])
def test_ceil_div_rejects_invalid_operands(numerator: int, denominator: int) -> None:
    with pytest.raises(InvalidArgument):
        ceil_div(numerator, denominator)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", 0),
        ("4096", 4096),
        ("512B", 512),
        ("512 bytes", 512),
        ("10KiB", 10 * KIB),
        ("10 kib", 10 * KIB),
        ("  4 KiB  ", 4 * KIB),
        ("1MiB", MIB),
        ("2GiB", 2 * GIB),
    ],
)
def test_parse_size_accepts_binary_units(text: str, expected: int) -> None:
    assert parse_size(text) == expected


@pytest.mark.parametrize("text", ["10KB", "1 MB", "4k", "2G"])
def test_parse_size_rejects_ambiguous_decimal_units(text: str) -> None:
    with pytest.raises(InvalidArgument, match="binárias"):
        parse_size(text)


@pytest.mark.parametrize("text", ["", "abc", "-1", "1.5KiB", "10 TiB", "KiB"])
def test_parse_size_rejects_malformed_input(text: str) -> None:
    with pytest.raises(InvalidArgument):
        parse_size(text)


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1 KiB"),
        (1536, "1,5 KiB"),
        (12 * KIB, "12 KiB"),
        (MIB + MIB // 4, "1,25 MiB"),
        (3 * GIB, "3 GiB"),
    ],
)
def test_format_bytes(size: int, expected: str) -> None:
    assert format_bytes(size) == expected


def test_format_bytes_exact_appends_byte_count() -> None:
    assert format_bytes(12 * KIB, exact=True) == "12 KiB (12288 B)"
    assert format_bytes(100, exact=True) == "100 B"


def test_format_bytes_rejects_negative() -> None:
    with pytest.raises(InvalidArgument):
        format_bytes(-1)


def test_format_ms() -> None:
    assert format_ms(0) == "0 ms"
    assert format_ms(250) == "250 ms"
