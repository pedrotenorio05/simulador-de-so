"""Monta o site estático da versão web em uma pasta (padrão: ``_site``).

Uso::

    python web/build.py            # gera _site/
    python -m http.server -d _site  # abre em http://localhost:8000

O site tem só arquivos estáticos:

- ``index.html``: o terminal no navegador (carrega o Pyodide de uma CDN);
- ``simulador_so.zip``: o pacote Python, sem caches, extraído pelo Pyodide;
- ``cenarios/*.txt`` e ``cenarios.json``: os cenários de demonstração;
- ``arquitetura.png``: a figura do README.

O GitHub Actions roda este script e publica a pasta no GitHub Pages
(``.github/workflows/site.yml``).
"""

import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "simulador_so"
SCENARIOS = ROOT / "tests" / "acceptance" / "scenarios"


def build(target: Path) -> list[Path]:
    """Gera o site em ``target`` (apagando o conteúdo anterior)."""
    if target.exists():
        shutil.rmtree(target)
    (target / "cenarios").mkdir(parents=True)
    shutil.copy(ROOT / "docs" / "arquitetura.png", target / "arquitetura.png")
    (target / ".nojekyll").write_text("")
    with zipfile.ZipFile(target / "simulador_so.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(PACKAGE.rglob("*.py")):
            z.write(path, path.relative_to(PACKAGE.parent).as_posix())
    scenarios = []
    for path in sorted(SCENARIOS.glob("*.txt")):
        shutil.copy(path, target / "cenarios" / path.name)
        first = path.read_text(encoding="utf-8").splitlines()[0]
        scenarios.append({"arquivo": path.name, "titulo": first.lstrip("# ").strip()})
    (target / "cenarios.json").write_text(
        json.dumps(scenarios, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    # Versão do conteúdo: entra no endereço dos arquivos que a página busca,
    # para o navegador não reaproveitar um pacote antigo do cache.
    digest = hashlib.sha256()
    for path in sorted(p for p in target.rglob("*") if p.is_file()):
        digest.update(path.relative_to(target).as_posix().encode())
        digest.update(path.read_bytes())
    page = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    page = page.replace("__BUILD__", digest.hexdigest()[:12])
    (target / "index.html").write_text(page, encoding="utf-8")
    return sorted(p for p in target.rglob("*") if p.is_file())


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site"
    files = build(out)
    print(f"site gerado em {out} ({len(files)} arquivos)")
