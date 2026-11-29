"""Disco rígido (HDD) simulado: geometria e estado da cabeça de leitura.

O HDD tem ``tracks`` trilhas, numeradas de 0 a ``tracks - 1``, e uma cabeça
que fica sobre uma trilha e se move num sentido. O custo de um acesso é o
**deslocamento da cabeça, em trilhas**; não há modelo de rotação nem de
tempo de transferência.

Conversão bloco lógico → trilha: os blocos do sistema de arquivos são
distribuídos em ordem e por igual entre as trilhas::

    trilha = ⌊bloco × trilhas / total_de_blocos⌋

Assim, blocos vizinhos ficam em trilhas vizinhas, e a primeira e a última
trilha recebem o primeiro e o último bloco do disco.
"""

from simulador_so.domain.errors import InvalidArgument
from simulador_so.domain.validation import (
    require_non_negative_int,
    require_positive_int,
)
from simulador_so.io.models import Direction


def track_of_block(block: int, total_blocks: int, tracks: int) -> int:
    """Trilha onde fica um bloco lógico do sistema de arquivos."""
    require_positive_int(total_blocks, "total de blocos")
    require_positive_int(tracks, "número de trilhas")
    require_non_negative_int(block, "bloco")
    if block >= total_blocks:
        raise InvalidArgument(f"bloco {block} fora do disco (0 a {total_blocks - 1})")
    return block * tracks // total_blocks


SWAP_FRACTION = 10
"""O swap ocupa a última décima parte das trilhas (pelo menos uma)."""


def swap_track(slot: int, tracks: int) -> int:
    """Trilha de um slot de swap: a partição de swap fica no fim do disco.

    Os slots se distribuem, em ordem, pelas trilhas da partição, voltando ao
    início dela quando há mais slots que trilhas.
    """
    require_positive_int(tracks, "número de trilhas")
    require_non_negative_int(slot, "slot de swap")
    swap_tracks = max(1, tracks // SWAP_FRACTION)
    return tracks - swap_tracks + slot % swap_tracks


class HardDisk:
    """Geometria do HDD e posição/sentido atuais da cabeça."""

    def __init__(self, tracks: int, head: int = 0, direction: Direction = Direction.UP):
        self._tracks = require_positive_int(tracks, "número de trilhas")
        self._head = 0
        self._direction = direction
        self.position_head(head, direction)

    @property
    def tracks(self) -> int:
        return self._tracks

    @property
    def head(self) -> int:
        return self._head

    @property
    def direction(self) -> Direction:
        return self._direction

    def validate_track(self, track: int) -> int:
        require_non_negative_int(track, "trilha")
        if track >= self._tracks:
            raise InvalidArgument(
                f"trilha {track} fora do disco (0 a {self._tracks - 1})"
            )
        return track

    def position_head(self, track: int, direction: Direction | None = None) -> None:
        """Coloca a cabeça numa trilha (preparação de um experimento)."""
        self._head = self.validate_track(track)
        if direction is not None:
            self._direction = direction

    def _finish(self, track: int, direction: Direction) -> None:
        """Estado da cabeça ao fim de um atendimento."""
        self._head, self._direction = self.validate_track(track), direction
