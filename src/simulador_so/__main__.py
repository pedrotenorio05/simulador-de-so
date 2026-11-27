"""Ponto de entrada: ``python -m simulador_so``."""

from simulador_so.interfaces.cli.shell import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
