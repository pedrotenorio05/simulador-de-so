"""CRC por bloco, hash de referência e antivírus (§6.6; §6.7, item 8)."""

import pytest

from fs_helpers import snapshot
from security_helpers import login, secure_simulator
from simulador_so.app import Simulator
from simulador_so.config import AllocationMethod, FileSystemConfig
from simulador_so.domain.errors import CorruptedBlock, PermissionDenied
from simulador_so.filesystem.block_device import crc32
from simulador_so.filesystem.models import File
from simulador_so.security.audit import AuditOutcome
from simulador_so.security.integrity import TEST_SIGNATURE, AlertKind

TEXT = b"conteudo legitimo do relatorio"


@pytest.fixture
def sim() -> Simulator:
    simulator = secure_simulator()
    for name, data in (
        ("/rel.txt", TEXT),
        ("/cofre.txt", b"segredo guardado"),
        ("/limpo.txt", b"nada a declarar"),
    ):
        simulator.filesystem.create(name, 0)
        simulator.filesystem.write_file(name, data)
    simulator.filesystem.encrypt_file("/cofre.txt")
    return simulator


def block_of(sim: Simulator, path: str, position: int = 0) -> int:
    return sim.filesystem.stat(path).data_blocks[position]  # type: ignore[union-attr]


def kinds(sim: Simulator) -> list[tuple[AlertKind, str, tuple[int, ...]]]:
    return [(a.kind, a.path, a.blocks) for a in sim.security.antivirus_scan().alerts]


# --- CRC32 no dispositivo ------------------------------------------------------------


def test_every_stored_block_carries_its_crc(sim: Simulator) -> None:
    for block in sim.filesystem.device.blocks():
        if block.data is None:
            assert block.checksum is None
        else:
            assert block.checksum == crc32(block.data) and block.checksum_ok


def test_reading_a_corrupted_block_is_refused(sim: Simulator) -> None:
    sim.filesystem.corrupt_block(block_of(sim, "/rel.txt"))
    with pytest.raises(CorruptedBlock, match="CRC32"):
        sim.filesystem.read_file("/rel.txt")


def test_compaction_moves_corruption_instead_of_repairing_it() -> None:
    simulator = secure_simulator()
    fs = simulator.filesystem
    fs.format(
        FileSystemConfig(
            block_size=512, total_blocks=16, allocation=AllocationMethod.CONTIGUOUS
        )
    )
    for name in ("/a", "/b"):
        fs.create(name, 0)
        fs.write_file(name, name.encode() * 300)
    fs.delete("/a")
    fs.corrupt_block(fs.stat("/b").data_blocks[1])  # type: ignore[union-attr]
    assert fs.compact().blocks_moved > 0
    with pytest.raises(CorruptedBlock):
        fs.read_file("/b")
    alerts = [a.kind for a in simulator.security.antivirus_scan().alerts]
    assert alerts == [AlertKind.CORRUPTION]


# --- hash de referência -----------------------------------------------------


def test_references_follow_legitimate_writes(sim: Simulator) -> None:
    monitor, fs = sim.security.integrity, sim.filesystem
    number = fs.resolve("/rel.txt").inode
    first = monitor.reference(number)
    assert first is not None
    fs.write_file("/rel.txt", b"nova versao legitima")
    second = monitor.reference(number)
    assert second is not None and second != first
    assert kinds(sim) == []
    fs.delete("/rel.txt")
    assert monitor.reference(number) is None


def test_user_writes_with_permission_are_not_flagged(sim: Simulator) -> None:
    sim.filesystem.chmod("/limpo.txt", 0o666)
    login(sim, "carol")
    sim.filesystem.write_file("/limpo.txt", b"alterado por quem pode")
    sim.security.access.set_user(sim.security.credentials_for(0))
    assert kinds(sim) == []


def test_monitor_exposes_no_way_to_change_references(sim: Simulator) -> None:
    public = {name for name in dir(sim.security.integrity) if not name.startswith("_")}
    assert public == {"reference"}


# --- antivírus: os três tipos de alerta ----------------------------------------


def test_clean_disk_has_no_alerts(sim: Simulator) -> None:
    report = sim.security.antivirus_scan()
    assert report.clean
    assert (report.files_scanned, report.blocks_checked) == (4, 8)


def test_distinguishes_corruption_tampering_and_signature(sim: Simulator) -> None:
    sim.filesystem.create("/amostra.txt", 0)
    sim.filesystem.write_file("/amostra.txt", b"inicio " + TEST_SIGNATURE + b" fim")
    sim.filesystem.corrupt_block(block_of(sim, "/limpo.txt"), 3)
    sim.filesystem.tamper_block(block_of(sim, "/rel.txt"), 0, b"FRAUDE")
    cofre = block_of(sim, "/cofre.txt")
    current = sim.filesystem.device.read(cofre)
    assert current is not None
    sim.filesystem.tamper_block(cofre, 20, bytes([current[20] ^ 0xFF]))
    assert kinds(sim) == [
        (AlertKind.TAMPERING, "/rel.txt", (block_of(sim, "/rel.txt"),)),
        (AlertKind.TAMPERING, "/cofre.txt", (block_of(sim, "/cofre.txt"),)),
        (AlertKind.CORRUPTION, "/limpo.txt", (block_of(sim, "/limpo.txt"),)),
        (AlertKind.SIGNATURE, "/amostra.txt", (block_of(sim, "/amostra.txt"),)),
    ]


def test_tampering_is_invisible_to_crc_but_not_to_the_scan(sim: Simulator) -> None:
    block = block_of(sim, "/rel.txt")
    sim.filesystem.tamper_block(block, 0, b"FRAUDE")
    assert sim.filesystem.device.info(block).checksum_ok
    assert sim.filesystem.read_file("/rel.txt").content != TEXT  # lê sem erro
    assert kinds(sim) == [(AlertKind.TAMPERING, "/rel.txt", (block,))]


def test_signature_is_found_inside_encrypted_files(sim: Simulator) -> None:
    sim.filesystem.write_file("/cofre.txt", b"x" * 5000 + TEST_SIGNATURE)
    assert TEST_SIGNATURE not in b"".join(
        b.data or b"" for b in sim.filesystem.device.blocks()
    )
    [alert] = sim.security.antivirus_scan().alerts
    assert alert.kind is AlertKind.SIGNATURE
    assert alert.blocks == (block_of(sim, "/cofre.txt", 1),)
    assert "decifrado" in alert.detail


def test_signature_straddling_two_blocks_reports_both(sim: Simulator) -> None:
    size = sim.filesystem.device.block_size
    sim.filesystem.write_file("/rel.txt", b"a" * (size - 5) + TEST_SIGNATURE)
    [alert] = sim.security.antivirus_scan().alerts
    assert alert.blocks == (block_of(sim, "/rel.txt", 0), block_of(sim, "/rel.txt", 1))


def test_alerts_carry_actions_and_reach_the_audit_log(sim: Simulator) -> None:
    sim.filesystem.corrupt_block(block_of(sim, "/limpo.txt"))
    [alert] = sim.security.antivirus_scan().alerts
    assert "backup" in alert.action
    entries = sim.security.audit_entries()
    assert [e.action for e in entries[-3:]] == [
        "elevação ao modo núcleo",
        "antivírus: corrupção acidental",
        "varredura do antivírus",
    ]
    assert entries[-2].outcome is AuditOutcome.ALERT


def test_scan_and_raw_block_operations_require_admin(sim: Simulator) -> None:
    block = block_of(sim, "/rel.txt")
    login(sim, "alice")
    before = snapshot(sim.filesystem)
    for operation in (
        sim.security.antivirus_scan,
        lambda: sim.security.inspect_block(block),
        lambda: sim.security.search_blocks("legitimo"),
        lambda: sim.security.corrupt_block(block, 0),
        lambda: sim.security.tamper_block(block, 0, "x"),
    ):
        with pytest.raises(PermissionDenied, match="administrativo"):
            operation()
    assert snapshot(sim.filesystem) == before


def test_search_finds_plaintext_only_where_it_is_stored(sim: Simulator) -> None:
    assert sim.security.search_blocks("legitimo") == [block_of(sim, "/rel.txt")]
    assert sim.security.search_blocks("guardado") == []  # está cifrado


def test_contiguous_relocation_keeps_the_original_crc() -> None:
    simulator = secure_simulator()
    fs = simulator.filesystem
    fs.format(
        FileSystemConfig(
            block_size=512, total_blocks=16, allocation=AllocationMethod.CONTIGUOUS
        )
    )
    for name in ("/a", "/b"):
        fs.create(name, 0)
        fs.write_file(name, name.encode() * 100)
    file = fs.resolve("/a")
    assert isinstance(file, File)
    fs.corrupt_block(fs.stat("/a").data_blocks[0])  # type: ignore[union-attr]
    # cresce além do vizinho /b: o alocador precisa mudar /a de lugar
    extent = fs.allocator.resize(file.inode, file.extent, file.size, 512 * 3)
    assert extent.anchor is not None
    moved = fs.device.info(extent.anchor)
    assert extent.anchor != 1 and not moved.checksum_ok
