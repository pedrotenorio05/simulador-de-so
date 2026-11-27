"""Configuração do simulador.

A configuração é imutável e validada na criação: um simulador nunca é
montado a partir de parâmetros inconsistentes. Cada subsistema acrescenta
aqui sua própria seção de configuração quando for implementado.
"""

from dataclasses import dataclass

from simulador_so.domain.errors import ConfigurationError, InvalidArgument
from simulador_so.domain.validation import require_non_negative_int

DEFAULT_SEED = 42


@dataclass(frozen=True, slots=True)
class SimulatorConfig:
    """Parâmetros globais da simulação.

    ``seed`` alimenta o único gerador pseudoaleatório do simulador: a mesma
    semente, com a mesma configuração e os mesmos comandos, produz sempre o
    mesmo resultado.
    """

    seed: int = DEFAULT_SEED

    def __post_init__(self) -> None:
        try:
            require_non_negative_int(self.seed, "seed")
        except InvalidArgument as error:
            raise ConfigurationError(error.message) from error
