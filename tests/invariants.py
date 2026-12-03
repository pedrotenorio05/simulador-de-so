"""Verificador global dos invariantes de §11.2, sobre o simulador inteiro.

Cada subsistema já se verifica sozinho; aqui eles são conferidos juntos, e
também nas fronteiras entre eles (cofre de chaves × arquivos cifrados,
referências de integridade × blocos, processos × fila do disco).
"""

from simulador_so.app import Simulator
from simulador_so.filesystem.block_device import BlockKind
from simulador_so.filesystem.diagnostics import iter_files
from simulador_so.filesystem.models import ContentMode


def check_simulator(sim: Simulator) -> None:
    fs = sim.filesystem
    # Blocos: dono único e correto, nada referenciado depois de liberado.
    assert fs.verify_integrity() == []
    referenced: dict[int, int] = {}
    files = list(iter_files(fs.root))
    for file in files:
        blocks = (
            *fs.allocator.data_blocks(file.extent, file.size),
            *fs.allocator.overhead_blocks(file.extent, file.size),
        )
        for block in blocks:
            assert block not in referenced, f"bloco {block} em dois arquivos"
            referenced[block] = file.inode
            assert fs.device.info(block).owner == file.inode
    for block in fs.device.blocks():
        if block.kind is BlockKind.FREE:
            assert block.owner is None and block.data is None, block
            assert block.index not in referenced
        elif block.kind in (BlockKind.DATA, BlockKind.INDEX):
            assert referenced.get(block.index) == block.owner, block

    # Segurança × armazenamento: chave só para arquivo cifrado vivo;
    # referência de integridade para todo conteúdo armazenado.
    keys = sim.security.keys
    encrypted = {f.inode for f in files if f.encrypted}
    assert {i for i in keys._keys} == encrypted
    stored = {f.inode for f in files if f.content_mode is ContentMode.STORED}
    assert set(sim.security.integrity._references) == stored, "referência órfã"
    for file in files:
        reference = sim.security.integrity.reference(file.inode)
        if file.content_mode is ContentMode.STORED:
            assert reference is not None, f"{file.path} sem hash de referência"
            assert len(reference.block_hashes) == len(
                fs.allocator.data_blocks(file.extent, file.size)
            )

    # Memória: região reservada, molduras, tabelas e swap.
    sim.memory.region.check()
    sim.memory.segmentation.check()
    sim.memory.paging.check()

    # Processos e mutex.
    sim.processes.check()

    # Processos × disco: quem espera E/S espera uma requisição que existe.
    pending = {request.id for request in sim.io.pending}
    assert len(pending) == len(sim.io.pending)
    driver = sim.processes._driver
    in_flight: set[int] = set()
    if driver is not None:
        in_flight.update(driver.undelivered)
        if driver.current is not None:
            in_flight.add(driver.current.request.id)
    for request_id in sim.processes._waiting:
        assert request_id in pending | in_flight, (
            f"espera pela E/S #{request_id} perdida"
        )
