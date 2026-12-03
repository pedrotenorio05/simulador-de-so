"""ACL por usuário e grupo (POSIX.1e), aplicada dentro do FS (etapa 3)."""

import itertools
import random

import pytest

from fs_helpers import snapshot
from security_helpers import login, secure_simulator
from simulador_so.app import Simulator
from simulador_so.domain.errors import (
    InvalidArgument,
    PermissionDenied,
    UnknownPrincipal,
)
from simulador_so.security.permissions import (
    AccessClass,
    Acl,
    Credentials,
    Permission,
    decide,
    format_bits,
    format_mode,
    parse_bits,
)

PLAN = "/projeto/plano.txt"


@pytest.fixture
def sim() -> Simulator:
    """alice:dev é dona de /projeto (750) e do plano (640); carol é de fora."""
    simulator = secure_simulator()
    simulator.security.add_group("auditoria", ["carol"])
    return simulator


def as_alice(sim: Simulator) -> None:
    login(sim, "alice")


# --- a regra de decisão ---------------------------------------------------------

ALICE = Credentials(uid=10, gid=10, groups=frozenset({10, 50}), name="alice")
BOB = Credentials(uid=11, gid=11, groups=frozenset({11, 50}), name="bob")
CAROL = Credentials(uid=12, gid=12, groups=frozenset({12, 60}), name="carol")
DAVE = Credentials(uid=13, gid=13, groups=frozenset({13}), name="dave")
R, W, RW = Permission.READ, Permission.WRITE, Permission.READ | Permission.WRITE


def check(who: Credentials, acl: Acl, wanted: Permission, mode: int = 0o640) -> tuple:
    decision = decide(who, owner=10, group=50, mode=mode, wanted=wanted, acl=acl)
    return decision.allowed, decision.access_class


def test_without_acl_the_classic_rule_applies() -> None:
    assert check(CAROL, Acl(), R) == (False, AccessClass.OTHERS)
    assert check(BOB, Acl(), R) == (True, AccessClass.GROUP)


def test_named_user_entry_grants_and_is_limited_by_the_mask() -> None:
    acl = Acl().with_entry("user", 12, 0o6, group_bits=0o4)
    assert acl.mask == 0o6
    assert check(CAROL, acl, RW) == (True, AccessClass.NAMED_USER)
    narrowed = acl.with_mask(0o4)
    assert check(CAROL, narrowed, R) == (True, AccessClass.NAMED_USER)
    assert check(CAROL, narrowed, W) == (False, AccessClass.NAMED_USER)


def test_owner_is_never_limited_by_the_mask() -> None:
    acl = Acl().with_entry("user", 12, 0o6, group_bits=0o4).with_mask(0)
    assert check(ALICE, acl, RW) == (True, AccessClass.OWNER)


def test_named_user_entry_beats_group_membership() -> None:
    acl = Acl().with_entry("user", 11, 0, group_bits=0o4)  # bob: nada
    assert check(BOB, acl, R) == (False, AccessClass.NAMED_USER)


def test_any_matching_group_entry_may_grant() -> None:
    acl = Acl().with_entry("group", 60, 0o6, group_bits=0o4)
    assert check(CAROL, acl, W) == (True, AccessClass.NAMED_GROUP)
    assert check(BOB, acl, R) == (True, AccessClass.GROUP)
    assert check(BOB, acl, W) == (False, AccessClass.GROUP)  # não cai em outros


def test_matched_group_that_denies_does_not_fall_back_to_others() -> None:
    acl = Acl().with_entry("group", 60, 0, group_bits=0o4)
    assert check(CAROL, acl, R, mode=0o644) == (False, AccessClass.NAMED_GROUP)
    assert check(DAVE, acl, R, mode=0o644) == (True, AccessClass.OTHERS)


def test_mask_also_limits_the_owning_group() -> None:
    acl = Acl().with_entry("user", 12, 0o4, group_bits=0o6).with_mask(0o4)
    assert check(BOB, acl, W, mode=0o660) == (False, AccessClass.GROUP)


def test_mask_is_recalculated_as_the_union_of_the_group_class() -> None:
    acl = Acl().with_entry("user", 12, 0o4, group_bits=0o1)
    acl = acl.with_entry("group", 60, 0o2, group_bits=0o1)
    assert acl.mask == 0o7
    acl = acl.without_entry("user", 12, group_bits=0o1)
    assert acl.mask == 0o3
    assert acl.without_entry("group", 60, group_bits=0o1).empty


@pytest.mark.parametrize("seed", range(30))
def test_acl_never_grants_more_than_entry_and_mask(seed: int) -> None:
    rng = random.Random(seed)
    acl = Acl()
    for _ in range(rng.randint(1, 4)):
        kind = rng.choice(["user", "group"])
        principal = rng.choice([11, 12, 13] if kind == "user" else [50, 60])
        acl = acl.with_entry(kind, principal, rng.randrange(8), rng.randrange(8))
    if rng.random() < 0.5:
        acl = acl.with_mask(rng.randrange(8))
    mode = rng.randrange(0o1000)
    for who, bit in itertools.product((BOB, CAROL, DAVE), (R, W)):
        allowed, access_class = check(who, acl, bit, mode)
        if access_class in (AccessClass.NAMED_USER, AccessClass.NAMED_GROUP):
            assert not allowed or acl.mask & bit
        if access_class is AccessClass.NAMED_USER:
            assert allowed == bool(acl.user(who.uid) & acl.mask & bit)  # type: ignore[operator]


@pytest.mark.parametrize(
    ("text", "bits"),
    [("rwx", 7), ("rw-", 6), ("r-x", 5), ("rw", 6), ("-", 0), ("4", 4)],
)
def test_parse_bits(text: str, bits: int) -> None:
    assert parse_bits(text) == bits
    assert format_bits(bits) in ("rwx", "rw-", "r-x", "---", "r--")


@pytest.mark.parametrize("text", ["", "rwxr", "rr", "abc", "8"])
def test_parse_bits_rejects_garbage(text: str) -> None:
    with pytest.raises(InvalidArgument):
        parse_bits(text)


def test_format_mode_marks_acl_with_plus() -> None:
    assert format_mode(0o640, acl=True) == "-rw-r-----+"


# --- dentro do sistema de arquivos ----------------------------------------------


def test_named_user_reads_file_outside_his_classes(sim: Simulator) -> None:
    as_alice(sim)
    sim.security.setfacl(PLAN, "u:carol:rw-", None)
    sim.security.setfacl("/projeto", "u:carol:--x", None)
    login(sim, "carol")
    assert sim.filesystem.read_file(PLAN).content == b"segredo do projeto"
    sim.filesystem.write_file(PLAN, b"carol esteve aqui")


def test_named_group_entry_applies_to_its_members(sim: Simulator) -> None:
    as_alice(sim)
    sim.security.setfacl(PLAN, "g:auditoria:r--", None)
    sim.security.setfacl("/projeto", "g:auditoria:r-x", None)
    login(sim, "carol")
    assert sim.filesystem.read_file(PLAN).content == b"segredo do projeto"
    with pytest.raises(PermissionDenied, match=r"grupo nomeado \(ACL\)"):
        sim.filesystem.write_file(PLAN, b"x")


def test_mask_restricts_and_denial_explains_it(sim: Simulator) -> None:
    as_alice(sim)
    sim.security.setfacl(PLAN, "u:carol:rw-", None)
    sim.security.setfacl("/projeto", "u:carol:--x", None)
    listing = sim.security.setfacl(PLAN, "m::r--", None)
    assert listing.mask == 0o4
    login(sim, "carol")
    with pytest.raises(PermissionDenied) as error:
        sim.filesystem.write_file(PLAN, b"x")
    message = str(error.value)
    assert "usuário nomeado (ACL)" in message
    assert "-rw-r-----+" in message
    assert "máscara r--" in message


def test_only_owner_or_admin_changes_the_acl(sim: Simulator) -> None:
    sim.filesystem.chmod("/projeto", 0o755)
    login(sim, "bob")
    before = snapshot(sim.filesystem)
    with pytest.raises(PermissionDenied, match="alterar a ACL"):
        sim.security.setfacl(PLAN, "u:bob:rw-", None)
    assert snapshot(sim.filesystem) == before
    login(sim, "alice")
    sim.security.setfacl(PLAN, "u:bob:rw-", None)


def test_removing_entries_and_clearing(sim: Simulator) -> None:
    as_alice(sim)
    sim.security.setfacl(PLAN, "u:carol:r--", None)
    sim.security.setfacl(PLAN, "g:auditoria:r--", None)
    listing = sim.security.setfacl_remove(PLAN, "u:carol", None)
    assert listing.users == () and listing.groups == (("auditoria", 4),)
    assert not sim.security.setfacl_clear(PLAN, None).extended
    assert sim.filesystem.stat(PLAN).acl is False


def test_acl_survives_mv_and_dies_with_the_file(sim: Simulator) -> None:
    as_alice(sim)
    sim.security.setfacl(PLAN, "u:carol:r--", None)
    sim.filesystem.move(PLAN, "/projeto/v2.txt")
    assert sim.security.getfacl("/projeto/v2.txt", None).users == (("carol", 4),)
    sim.filesystem.delete("/projeto/v2.txt")
    sim.filesystem.create(PLAN, 0)
    assert not sim.security.getfacl(PLAN, None).extended


def test_acl_changes_are_audited(sim: Simulator) -> None:
    as_alice(sim)
    sim.security.setfacl(PLAN, "u:carol:r--", None)
    sim.security.access.set_user(sim.security.credentials_for(0))  # root
    entries = sim.security.audit_entries()
    [entry] = [e for e in entries if e.action == "setfacl"]
    assert entry.actor == "alice"
    assert entry.detail == "definir u:carol:r--"


@pytest.mark.parametrize(
    ("spec", "error", "message"),
    [
        ("u:ninguem:r--", UnknownPrincipal, "ninguem"),
        ("g:fantasma:r--", UnknownPrincipal, "fantasma"),
        ("x:carol:r--", InvalidArgument, "entrada de ACL inválida"),
        ("u:carol", InvalidArgument, "entrada de ACL inválida"),
        ("u::r--", InvalidArgument, "entrada de ACL inválida"),
        ("m:carol:r--", InvalidArgument, "entrada de ACL inválida"),
        ("u:carol:rwz", InvalidArgument, "permissões inválidas"),
        ("m::r--", InvalidArgument, "só existe com entradas"),
    ],
)
def test_invalid_specs_change_nothing(
    sim: Simulator, spec: str, error: type[Exception], message: str
) -> None:
    as_alice(sim)
    before = snapshot(sim.filesystem)
    with pytest.raises(error, match=message):
        sim.security.setfacl(PLAN, spec, None)
    assert snapshot(sim.filesystem) == before


def test_removing_a_missing_entry_is_an_error(sim: Simulator) -> None:
    as_alice(sim)
    with pytest.raises(InvalidArgument, match="não tem essa entrada"):
        sim.security.setfacl_remove(PLAN, "u:carol", None)
    with pytest.raises(InvalidArgument, match="não se remove"):
        sim.security.setfacl_remove(PLAN, "m:", None)
