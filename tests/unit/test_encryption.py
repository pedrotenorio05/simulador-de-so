"""Criptografia em repouso (§6.5; §6.7, itens 6 e 7)."""

import pytest

from fs_helpers import snapshot
from security_helpers import login, secure_simulator
from simulador_so.app import Simulator
from simulador_so.config import AllocationMethod, FileSystemConfig
from simulador_so.domain.errors import (
    DecryptionFailed,
    InvalidArgument,
    NoSpace,
    PermissionDenied,
)
from simulador_so.security.encryption import NONCE_SIZE, OVERHEAD, KeyStore

SECRET = b"nota da prova: 9,5 - nao contar a ninguem"
PATH = "/home/alice/diario.txt"


@pytest.fixture
def sim() -> Simulator:
    simulator = secure_simulator()
    login(simulator, "alice")
    simulator.filesystem.create(PATH, 0)
    simulator.filesystem.write_file(PATH, SECRET)
    return simulator


def raw_bytes(sim: Simulator) -> bytes:
    """Todo o conteúdo bruto do disco, bloco a bloco."""
    return b"".join(block.data or b"" for block in sim.filesystem.device.blocks())


def inode(sim: Simulator) -> int:
    return sim.filesystem.resolve(PATH).inode


# --- KeyStore isolado ------------------------------------------------------------


def test_round_trip_and_layout() -> None:
    keys = KeyStore()
    keys.create_key(7)
    blob = keys.encrypt(7, SECRET)
    assert len(blob) == len(SECRET) + OVERHEAD
    assert SECRET not in blob
    assert keys.decrypt(7, blob) == SECRET


def test_empty_content_is_still_authenticated() -> None:
    keys = KeyStore()
    keys.create_key(1)
    blob = keys.encrypt(1, b"")
    assert len(blob) == OVERHEAD
    assert keys.decrypt(1, blob) == b""
    with pytest.raises(DecryptionFailed):
        keys.decrypt(1, blob[:-1] + bytes([blob[-1] ^ 1]))


def test_every_write_uses_a_fresh_nonce() -> None:
    keys = KeyStore()
    keys.create_key(1)
    blobs = [keys.encrypt(1, SECRET) for _ in range(200)]
    nonces = {blob[:NONCE_SIZE] for blob in blobs}
    assert len(nonces) == 200
    assert len(set(blobs)) == 200  # mesmo texto, ciphertexts diferentes


@pytest.mark.parametrize("position", [0, NONCE_SIZE, NONCE_SIZE + 5, -1])
def test_any_flipped_bit_is_rejected(position: int) -> None:
    keys = KeyStore()
    keys.create_key(1)
    blob = bytearray(keys.encrypt(1, SECRET))
    blob[position] ^= 0x80
    with pytest.raises(DecryptionFailed, match="adulterado"):
        keys.decrypt(1, bytes(blob))


def test_wrong_key_and_wrong_inode_are_rejected() -> None:
    keys = KeyStore()
    keys.create_key(1)
    keys.create_key(2)
    blob = keys.encrypt(1, SECRET)
    with pytest.raises(DecryptionFailed):
        keys.decrypt(2, blob)  # outra chave e outro AAD
    keys._replace_key_for_tests(1)
    with pytest.raises(DecryptionFailed, match="chave incorreta"):
        keys.decrypt(1, blob)


def test_truncated_or_keyless_content_is_rejected() -> None:
    keys = KeyStore()
    keys.create_key(1)
    with pytest.raises(DecryptionFailed, match="truncado"):
        keys.decrypt(1, b"curto")
    with pytest.raises(DecryptionFailed, match="não há chave"):
        keys.decrypt(9, b"x" * 40)


def test_key_material_never_shows_in_repr() -> None:
    keys = KeyStore()
    keys.create_key(1)
    key = keys._keys[1]
    assert key.hex() not in repr(keys) and repr(key) not in repr(keys)


# --- integrado ao sistema de arquivos ------------------------------------------


def test_plaintext_never_reaches_the_blocks(sim: Simulator) -> None:
    assert SECRET in raw_bytes(sim)
    info = sim.filesystem.encrypt_file(PATH)
    assert SECRET not in raw_bytes(sim)
    assert b"nota da prova" not in raw_bytes(sim)
    assert (info.size, info.stored_size, info.encrypted) == (
        len(SECRET),
        len(SECRET) + OVERHEAD,
        True,
    )
    assert sim.filesystem.read_file(PATH).content == SECRET


def test_writes_to_an_encrypted_file_are_encrypted_before_allocation(
    sim: Simulator,
) -> None:
    sim.filesystem.encrypt_file(PATH)
    new = b"segundo segredo, maior que o primeiro " * 200  # vários blocos
    info, previous = sim.filesystem.write_file(PATH, new)
    assert previous == len(SECRET)
    assert info.size == len(new) and info.stored_size == len(new) + OVERHEAD
    assert b"segundo segredo" not in raw_bytes(sim)
    assert sim.filesystem.read_file(PATH).content == new


def test_empty_encrypted_file(sim: Simulator) -> None:
    sim.filesystem.write_file(PATH, b"")
    info = sim.filesystem.encrypt_file(PATH)
    assert (info.size, info.stored_size, len(info.data_blocks)) == (0, OVERHEAD, 1)
    assert sim.filesystem.read_file(PATH).content == b""


def test_tampered_ciphertext_fails_authentication(sim: Simulator) -> None:
    sim.filesystem.encrypt_file(PATH)
    block = sim.filesystem.stat(PATH).data_blocks[0]  # type: ignore[union-attr]
    sim.security.access.set_user(sim.security.credentials_for(0))
    current = sim.filesystem.device.read(block)
    assert current is not None
    different = bytes([current[NONCE_SIZE + 3] ^ 0xFF])  # nunca igual ao atual
    sim.filesystem.tamper_block(block, NONCE_SIZE + 3, different)
    with pytest.raises(DecryptionFailed, match="adulterado"):
        sim.filesystem.read_file(PATH)


def test_wrong_key_fails_authentication(sim: Simulator) -> None:
    sim.filesystem.encrypt_file(PATH)
    sim.security.keys._replace_key_for_tests(inode(sim))
    with pytest.raises(DecryptionFailed, match="chave incorreta"):
        sim.filesystem.read_file(PATH)


def test_decrypt_restores_plaintext_and_drops_the_key(sim: Simulator) -> None:
    sim.filesystem.encrypt_file(PATH)
    info = sim.filesystem.decrypt_file(PATH)
    assert not info.encrypted and info.stored_size == len(SECRET)
    assert not sim.security.keys.has_key(inode(sim))
    assert sim.filesystem.read_file(PATH).content == SECRET


def test_delete_shreds_the_key(sim: Simulator) -> None:
    sim.filesystem.encrypt_file(PATH)
    number = inode(sim)
    sim.filesystem.delete(PATH)
    assert not sim.security.keys.has_key(number)


def test_encryption_failure_leaves_everything_unchanged() -> None:
    simulator = secure_simulator()
    config = FileSystemConfig(
        block_size=512, total_blocks=8, allocation=AllocationMethod.CONTIGUOUS
    )
    simulator.filesystem.format(config)
    fs = simulator.filesystem
    fs.create("/a", 0)
    fs.write_file("/a", b"x" * 512)  # 1 bloco cheio
    fs.create("/b", 0)
    fs.write_file("/b", b"y" * 512 * 6)  # ocupa o resto do disco
    before = snapshot(fs)
    with pytest.raises(NoSpace):
        fs.encrypt_file("/a")  # +28 B exigem um segundo bloco
    assert snapshot(fs) == before
    assert not simulator.security.keys.has_key(fs.resolve("/a").inode)
    assert fs.read_file("/a").content == b"x" * 512


def test_cannot_encrypt_twice_or_decrypt_plain_files(sim: Simulator) -> None:
    with pytest.raises(InvalidArgument, match="não está cifrado"):
        sim.filesystem.decrypt_file(PATH)
    sim.filesystem.encrypt_file(PATH)
    with pytest.raises(InvalidArgument, match="já está cifrado"):
        sim.filesystem.encrypt_file(PATH)


def test_synthetic_files_cannot_be_encrypted(sim: Simulator) -> None:
    sim.filesystem.create("/home/alice/s.txt", 10)
    with pytest.raises(InvalidArgument, match="sintético"):
        sim.filesystem.encrypt_file("/home/alice/s.txt")


def test_only_owner_or_admin_may_encrypt(sim: Simulator) -> None:
    sim.filesystem.chmod("/home/alice", 0o755)
    sim.filesystem.chmod(PATH, 0o666)  # bob pode até escrever, mas não é o dono
    login(sim, "bob")
    before = snapshot(sim.filesystem)
    with pytest.raises(PermissionDenied, match="só o dono"):
        sim.filesystem.encrypt_file(PATH)
    assert snapshot(sim.filesystem) == before
    sim.security.access.set_user(sim.security.credentials_for(0))
    assert sim.filesystem.encrypt_file(PATH).encrypted


def test_permissions_still_guard_encrypted_files(sim: Simulator) -> None:
    sim.filesystem.encrypt_file(PATH)
    login(sim, "carol")
    with pytest.raises(PermissionDenied):
        sim.filesystem.read_file(PATH)


def test_format_forgets_every_key(sim: Simulator) -> None:
    sim.filesystem.encrypt_file(PATH)
    sim.security.access.set_user(sim.security.credentials_for(0))
    sim.filesystem.format(sim.filesystem.config)
    assert repr(sim.security.keys) == "KeyStore(0 chaves)"


def test_a_repeated_nonce_is_never_used(monkeypatch: pytest.MonkeyPatch) -> None:
    import simulador_so.security.encryption as encryption

    keys = KeyStore()
    keys.create_key(1)
    sequence = iter([b"\x01" * NONCE_SIZE, b"\x01" * NONCE_SIZE, b"\x02" * NONCE_SIZE])
    monkeypatch.setattr(encryption.secrets, "token_bytes", lambda n: next(sequence))
    first, second = keys.encrypt(1, SECRET), keys.encrypt(1, SECRET)
    assert first[:NONCE_SIZE] == b"\x01" * NONCE_SIZE
    assert second[:NONCE_SIZE] == b"\x02" * NONCE_SIZE  # o repetido foi descartado
