"""Catálogo: monta o registro com os comandos de todas as etapas disponíveis.

Cada etapa expõe uma função ``register(registry)`` em seu próprio módulo de
comandos; acrescentar uma etapa é acrescentar uma linha aqui.
"""

from simulador_so.interfaces.cli import (
    fs_commands,
    general_commands,
    io_commands,
    memory_commands,
    process_commands,
    security_commands,
    storage_commands,
)
from simulador_so.interfaces.cli.commands import CommandRegistry


def build_registry() -> CommandRegistry:
    registry = CommandRegistry()
    general_commands.register(registry)
    fs_commands.register(registry)
    io_commands.register(registry)
    storage_commands.register(registry)
    security_commands.register(registry)
    security_commands.register_protection(registry)
    memory_commands.register(registry)
    process_commands.register(registry)
    return registry
