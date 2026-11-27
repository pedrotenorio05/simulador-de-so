"""Utilitários dos testes da etapa 3."""

from simulador_so.app import Simulator, build_simulator
from simulador_so.config import MIN_PBKDF2_ITERATIONS, SecurityConfig, SimulatorConfig

FAST_SECURITY = SecurityConfig(pbkdf2_iterations=MIN_PBKDF2_ITERATIONS)
"""Mesma lógica, custo baixo: os testes não precisam de 600 mil iterações."""

PASSWORDS = {
    "alice": "senha-da-alice",
    "bob": "senha-do-bob",
    "carol": "senha-da-carol",
}


def secure_simulator() -> Simulator:
    """Simulador com alice e bob no grupo ``dev``, carol fora dele.

    ``/projeto`` pertence a alice:dev com modo 750; ``/projeto/plano.txt``
    pertence a alice:dev com modo 640. A sessão volta a ser de root.
    """
    simulator = build_simulator(SimulatorConfig(seed=42, security=FAST_SECURITY))
    security, fs = simulator.security, simulator.filesystem
    for name, password in PASSWORDS.items():
        security.add_user(name, password, home=True)
    security.add_group("dev", ["alice", "bob"])
    fs.mkdir("/projeto")
    fs.create("/projeto/plano.txt", 0)
    fs.write_file("/projeto/plano.txt", b"segredo do projeto")
    alice = security.identity.user("alice").uid
    dev = security.identity.group("dev").gid
    for path, mode in (("/projeto", 0o750), ("/projeto/plano.txt", 0o640)):
        fs.chown(path, alice, dev)
        fs.chmod(path, mode)
    return simulator


def login(simulator: Simulator, name: str) -> None:
    simulator.security.login(name, PASSWORDS[name])
