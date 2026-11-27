"""Regra rwx pura: dono → grupo → outros, formatação e leitura de modos."""

import itertools

import pytest

from simulador_so.domain.errors import InvalidArgument
from simulador_so.security.permissions import (
    KERNEL,
    AccessClass,
    Credentials,
    Permission,
    decide,
    format_mode,
    parse_mode,
)

OWNER, GROUP = 1000, 2000
OWNER_USER = Credentials(1000, 1000, frozenset({1000, GROUP}), "dono")
GROUP_USER = Credentials(1001, 1001, frozenset({1001, GROUP}), "colega")
OTHER_USER = Credentials(1002, 1002, frozenset({1002}), "estranho")
ADMIN = Credentials(1003, 1003, frozenset({1003, 1}), "adm", is_admin=True)


def reference(credentials: Credentials, mode: int, wanted: Permission) -> bool:
    """Modelo independente, bit a bit, da mesma regra."""
    if credentials.is_admin:
        return True
    if credentials.uid == OWNER:
        shift = 6
    elif GROUP in credentials.groups:
        shift = 3
    else:
        shift = 0
    return all(mode & (int(bit) << shift) for bit in Permission if bit & wanted)


@pytest.mark.parametrize("who", [OWNER_USER, GROUP_USER, OTHER_USER, ADMIN])
def test_rwx_matrix_matches_reference_for_every_mode(who: Credentials) -> None:
    wanted_values = [
        Permission(value) for value in range(1, 8)
    ]  # r, w, x e combinações
    for mode, wanted in itertools.product(range(0o1000), wanted_values):
        decision = decide(who, OWNER, GROUP, mode, wanted)
        assert decision.allowed is reference(who, mode, wanted), (who.name, oct(mode))


def test_only_one_class_is_consulted() -> None:
    # dono sem r, mas grupo e outros com r: o dono continua sem leitura
    decision = decide(OWNER_USER, OWNER, GROUP, 0o044, Permission.READ)
    assert not decision.allowed
    assert decision.access_class is AccessClass.OWNER
    # membro do grupo sem r, mas outros com r: o membro continua sem leitura
    decision = decide(GROUP_USER, OWNER, GROUP, 0o604, Permission.READ)
    assert not decision.allowed
    assert decision.access_class is AccessClass.GROUP


def test_admin_and_kernel_have_full_access() -> None:
    assert decide(ADMIN, OWNER, GROUP, 0, Permission.READ).access_class is (
        AccessClass.ADMIN
    )
    decision = decide(KERNEL, OWNER, GROUP, 0, Permission.WRITE)
    assert decision.allowed and decision.access_class is AccessClass.KERNEL


@pytest.mark.parametrize(
    ("mode", "directory", "text"),
    [
        (0o750, True, "drwxr-x---"),
        (0o644, False, "-rw-r--r--"),
        (0o000, False, "----------"),
        (0o777, True, "drwxrwxrwx"),
    ],
)
def test_format_mode(mode: int, directory: bool, text: str) -> None:
    assert format_mode(mode, directory=directory) == text


@pytest.mark.parametrize(("text", "mode"), [("750", 0o750), ("0644", 0o644), ("0", 0)])
def test_parse_mode(text: str, mode: int) -> None:
    assert parse_mode(text) == mode


@pytest.mark.parametrize("text", ["", "abc", "778", "1000", "rwx", "-1"])
def test_parse_mode_rejects_invalid_text(text: str) -> None:
    with pytest.raises(InvalidArgument):
        parse_mode(text)
