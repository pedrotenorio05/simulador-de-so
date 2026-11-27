import hmac

import pytest

from simulador_so.domain.errors import InvalidArgument, UnknownPrincipal
from simulador_so.security.authentication import (
    GENERIC_FAILURE,
    SALT_BYTES,
    Authenticator,
    PasswordHasher,
    fail,
)
from simulador_so.security.identity import (
    ADMIN_GID,
    FIRST_GROUP_ID,
    FIRST_USER_ID,
    ROOT_UID,
    IdentityStore,
)

SECRET = "segredo-forte"


@pytest.fixture
def hasher() -> PasswordHasher:
    return PasswordHasher(iterations=1_000, min_length=8)


# --- hash de senha -------------------------------------------------------------


def test_hash_does_not_contain_the_password(hasher: PasswordHasher) -> None:
    stored = hasher.hash(SECRET)
    assert stored.algorithm == "pbkdf2_sha256"
    assert stored.iterations == 1_000
    assert len(stored.salt) == SALT_BYTES
    assert SECRET.encode() not in stored.digest + stored.salt
    assert SECRET not in repr(stored)
    assert stored.salt.hex() not in repr(stored)


def test_same_password_gets_different_salts_and_digests(hasher: PasswordHasher) -> None:
    first, second = hasher.hash(SECRET), hasher.hash(SECRET)
    assert first.salt != second.salt
    assert first.digest != second.digest
    assert hasher.verify(SECRET, first) and hasher.verify(SECRET, second)


def test_verify_rejects_wrong_password(hasher: PasswordHasher) -> None:
    stored = hasher.hash(SECRET)
    assert not hasher.verify("segredo-fraco", stored)


def test_verify_uses_constant_time_comparison(
    hasher: PasswordHasher, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[bytes, bytes]] = []
    original = hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return original(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    stored = hasher.hash(SECRET)
    hasher.verify(SECRET, stored)
    assert len(calls) == 1


def test_iterations_are_stored_with_the_hash() -> None:
    weak = PasswordHasher(iterations=1_000, min_length=8).hash(SECRET)
    strong = PasswordHasher(iterations=2_000, min_length=8)
    assert strong.verify(SECRET, weak)  # verifica com as iterações do hash salvo


@pytest.mark.parametrize("password", ["", "curta", "1234567"])
def test_minimum_password_length(hasher: PasswordHasher, password: str) -> None:
    with pytest.raises(InvalidArgument, match="ao menos 8 caracteres"):
        hasher.hash(password)


# --- autenticação ---------------------------------------------------------------


def make_account(hasher: PasswordHasher) -> tuple[IdentityStore, Authenticator]:
    store = IdentityStore()
    store.add_user("alice", hasher.hash(SECRET))
    return store, Authenticator(hasher, max_failed_logins=3)


def test_successful_login_resets_the_failure_counter(hasher: PasswordHasher) -> None:
    store, auth = make_account(hasher)
    alice = store.user("alice")
    assert not auth.check(alice, "errada!!").success
    assert alice.failed_logins == 1
    assert auth.check(alice, SECRET).success
    assert alice.failed_logins == 0


def test_account_is_locked_after_repeated_failures(hasher: PasswordHasher) -> None:
    store, auth = make_account(hasher)
    alice = store.user("alice")
    outcomes = [auth.check(alice, "errada!!") for _ in range(3)]
    assert [o.locked_now for o in outcomes] == [False, False, True]
    assert alice.locked
    blocked = auth.check(alice, SECRET)  # nem a senha certa passa
    assert (blocked.success, blocked.reason) == (False, "conta bloqueada")


@pytest.mark.parametrize(
    ("name", "password", "reason"),
    [
        ("ninguem", SECRET, "usuário inexistente"),
        ("alice", "errada!!", "senha incorreta"),
        ("root", SECRET, "conta sem senha definida"),
    ],
)
def test_failures_are_indistinguishable_to_the_user(
    hasher: PasswordHasher, name: str, password: str, reason: str
) -> None:
    store, auth = make_account(hasher)
    outcome = auth.check(store.find_user(name), password)
    assert (outcome.success, outcome.reason) == (False, reason)  # para a auditoria
    assert fail().message == GENERIC_FAILURE  # o que o usuário vê, sempre igual


def test_unknown_user_costs_a_derivation(
    hasher: PasswordHasher, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = []
    monkeypatch.setattr(hasher, "burn", lambda password: calls.append(password))
    Authenticator(hasher, 3).check(None, SECRET)
    assert calls == [SECRET]


# --- identidades ----------------------------------------------------------------


def test_root_exists_without_password_and_is_admin() -> None:
    store = IdentityStore()
    root = store.user("root")
    assert (root.uid, root.password) == (ROOT_UID, None)
    assert store.is_admin(ROOT_UID)


def test_users_get_a_private_group() -> None:
    store = IdentityStore()
    alice = store.add_user("alice", None)
    assert alice.uid == alice.primary_gid == FIRST_USER_ID
    assert store.group_name(alice.primary_gid) == "alice"
    assert store.group_ids(alice.uid) == {FIRST_USER_ID}
    assert not store.is_admin(alice.uid)


def test_groups_and_admin_membership() -> None:
    store = IdentityStore()
    alice = store.add_user("alice", None)
    dev = store.add_group("dev")
    assert dev.gid == FIRST_GROUP_ID
    store.add_member(alice, dev)
    store.add_member(alice, store.group("admin"))
    assert store.group_ids(alice.uid) == {alice.primary_gid, dev.gid, ADMIN_GID}
    assert store.is_admin(alice.uid)
    info = store.info(alice.uid)
    assert (info.primary_group, info.groups) == ("alice", ("admin", "dev"))


@pytest.mark.parametrize("name", ["Alice", "1abc", "a b", "", "x" * 33, "ã"])
def test_invalid_names(name: str) -> None:
    with pytest.raises(InvalidArgument, match="inválido"):
        IdentityStore().add_user(name, None)


def test_duplicates_are_rejected() -> None:
    store = IdentityStore()
    store.add_user("alice", None)
    with pytest.raises(InvalidArgument, match="já existe"):
        store.add_user("alice", None)
    with pytest.raises(InvalidArgument, match="grupo já existe"):
        store.add_group("alice")  # colide com o grupo privado de alice
    store.add_group("dev")
    with pytest.raises(InvalidArgument, match="grupo chamado"):
        store.add_user("dev", None)


def test_unknown_principals() -> None:
    store = IdentityStore()
    with pytest.raises(UnknownPrincipal):
        store.user("ninguem")
    with pytest.raises(UnknownPrincipal):
        store.group("ninguem")
    assert store.user_name(4242) == "4242"  # uid órfão aparece como número


def test_user_repr_hides_password_material(hasher: PasswordHasher) -> None:
    store = IdentityStore()
    alice = store.add_user("alice", hasher.hash(SECRET))
    assert repr(alice) == "User(uid=1000, name='alice')"
