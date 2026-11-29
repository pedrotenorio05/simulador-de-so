"""Criptografia em repouso com AES-GCM (biblioteca ``cryptography``).

Cada arquivo cifrado tem a própria chave de 256 bits, gerada pelo sistema
operacional real (``AESGCM.generate_key``, que usa ``os.urandom``). As chaves
ficam no :class:`KeyStore`, um cofre do núcleo **fora do disco simulado**:
os blocos guardam só ``nonce || ciphertext || tag``. Guardar a chave ao lado
do ciphertext anularia a proteção, porque quem lesse o disco teria ambos.

Detalhes:

- o nonce tem 96 bits, é aleatório e novo a cada gravação; o cofre recusa
  repetir um nonce já usado com a mesma chave (com AES-GCM, repetir nonce
  revela o XOR dos textos e permite forjar a etiqueta);
- os dados associados (AAD) são o número do inode. Assim o ciphertext de um
  arquivo, copiado para os blocos de outro, não é aceito;
- a etiqueta de 128 bits autentica o conteúdo: chave errada ou qualquer bit
  alterado faz a decifragem falhar com :class:`DecryptionFailed`, sem
  devolver dados parciais;
- apagar um arquivo descarta a chave (*crypto-shredding*): os bytes que
  sobrarem num bloco reaproveitado não podem mais ser decifrados.

Limitação didática: o cofre vive na memória do mesmo processo Python. Num
sistema real ele ficaria num módulo de hardware (TPM, Secure Enclave) ou
seria derivado da senha do usuário.
"""

import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from simulador_so.domain.errors import DecryptionFailed

KEY_BITS = 256
NONCE_SIZE = 12
TAG_SIZE = 16
OVERHEAD = NONCE_SIZE + TAG_SIZE
"""Bytes a mais no disco por arquivo cifrado: nonce e etiqueta."""


def _aad(inode: int) -> bytes:
    return b"simso-inode:" + inode.to_bytes(8, "big")


class KeyStore:
    """Cofre de chaves por inode, mantido pelo núcleo fora do disco."""

    overhead = OVERHEAD

    def __init__(self) -> None:
        self._keys: dict[int, bytes] = {}
        self._nonces: dict[int, set[bytes]] = {}

    def __repr__(self) -> str:  # nunca expõe material de chave
        return f"KeyStore({len(self._keys)} chaves)"

    def has_key(self, inode: int) -> bool:
        return inode in self._keys

    def create_key(self, inode: int) -> None:
        if inode in self._keys:
            raise ValueError(f"o inode {inode} já tem chave")
        self._keys[inode] = AESGCM.generate_key(bit_length=KEY_BITS)
        self._nonces[inode] = set()

    def forget(self, inode: int) -> None:
        """Descarta a chave (crypto-shredding). Ignora inodes sem chave."""
        self._keys.pop(inode, None)
        self._nonces.pop(inode, None)

    def clear(self) -> None:
        self._keys.clear()
        self._nonces.clear()

    def encrypt(self, inode: int, plaintext: bytes) -> bytes:
        key = self._key(inode)
        nonce = self._fresh_nonce(inode)
        return nonce + AESGCM(key).encrypt(nonce, plaintext, _aad(inode))

    def decrypt(self, inode: int, blob: bytes) -> bytes:
        if inode not in self._keys:
            raise DecryptionFailed(
                "falha na decifragem: não há chave para este arquivo"
            )
        if len(blob) < OVERHEAD:
            raise DecryptionFailed("falha na decifragem: conteúdo cifrado truncado")
        nonce, sealed = blob[:NONCE_SIZE], blob[NONCE_SIZE:]
        try:
            return AESGCM(self._keys[inode]).decrypt(nonce, sealed, _aad(inode))
        except InvalidTag:
            raise DecryptionFailed(
                "falha na decifragem: chave incorreta ou conteúdo adulterado "
                "(a etiqueta de autenticação do AES-GCM não confere)"
            ) from None

    def _key(self, inode: int) -> bytes:
        try:
            return self._keys[inode]
        except KeyError:
            raise DecryptionFailed(
                "falha na cifragem: não há chave para este arquivo"
            ) from None

    def _fresh_nonce(self, inode: int) -> bytes:
        used = self._nonces[inode]
        while True:
            nonce = secrets.token_bytes(NONCE_SIZE)
            if nonce not in used:
                used.add(nonce)
                return nonce

    def _replace_key_for_tests(self, inode: int) -> None:
        """Troca a chave por outra aleatória: só para demonstrar "chave errada"."""
        self._keys[inode] = AESGCM.generate_key(bit_length=KEY_BITS)
