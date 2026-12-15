# -*- coding: utf-8 -*-
"""
Empaquetador oficial de HydroTorrens para el Repositorio de Complementos de QGIS
(plugins.qgis.org). Valida los requisitos obligatorios del Pre-upload Checklist
y genera dist/hydro_torrens.zip con estructura exacta 'hydro_torrens/...', sin
__pycache__, .pyc, .git ni archivos temporales.

Uso:
    python scripts/build_release_zip.py
"""

from __future__ import annotations

import configparser
from pathlib import Path
import sys
import zipfile


PLUGIN_DIR = Path(__file__).resolve().parent.parent
TOP_FOLDER = "hydro_torrens"
DIST_DIR = PLUGIN_DIR / "dist"

EXCLUDED_DIRS = {
    "__pycache__",
    ".git",
    ".github",
    ".pytest_cache",
    ".mypy_cache",
    ".vscode",
    ".idea",
    "dist",
    "build",
    "docs",
    "scripts",
    "tests",
}
EXCLUDED_EXTS = {".pyc", ".pyo", ".pyd", ".tmp", ".bak", ".log", ".zip"}
EXCLUDED_FILES = {".DS_Store", "Thumbs.db", "desktop.ini"}


def validate_metadata() -> dict[str, str]:
    meta_path = PLUGIN_DIR / "metadata.txt"
    if not meta_path.is_file():
        raise FileNotFoundError("Falta metadata.txt en la raíz del plugin.")

    # Usar ConfigParser estándar (con interpolación activa), igual que plugins.qgis.org,
    # para detectar cualquier '%' sin escapar que rechazaría el servidor de QGIS.
    cfg = configparser.ConfigParser()
    cfg.read(meta_path, encoding="utf-8")
    if "general" not in cfg:
        raise ValueError("metadata.txt no contiene la sección [general].")

    g = {k: cfg.get("general", k) for k in cfg.options("general")}
    required = (
        "name",
        "qgisminimumversion",
        "supportsqt6",
        "description",
        "about",
        "version",
        "author",
        "email",
        "homepage",
        "repository",
        "tracker",
        "icon",
    )
    missing = [k for k in required if not str(g.get(k, "")).strip()]
    if missing:
        raise ValueError(f"Faltan campos obligatorios en metadata.txt: {', '.join(missing)}")

    icon_path = PLUGIN_DIR / g["icon"].strip()
    if not icon_path.is_file():
        raise FileNotFoundError(f"El icono declarado en metadata.txt no existe: {icon_path}")
    if icon_path.stat().st_size > 150 * 1024:
        raise ValueError(
            f"El icono '{icon_path.name}' pesa {icon_path.stat().st_size // 1024} KB (recomendado < 150 KB)."
        )

    lic_path = PLUGIN_DIR / "LICENSE"
    if not lic_path.is_file() or lic_path.stat().st_size < 10_000:
        raise ValueError("Falta el texto completo de la licencia GNU GPL v2 en LICENSE.")

    if not (PLUGIN_DIR / "__init__.py").is_file():
        raise FileNotFoundError("Falta __init__.py en la raíz del plugin.")

    return g


def should_include(rel_path: Path) -> bool:
    for part in rel_path.parts[:-1]:
        if part in EXCLUDED_DIRS:
            return False
    if rel_path.name in EXCLUDED_FILES:
        return False
    if rel_path.suffix.lower() in EXCLUDED_EXTS:
        return False
    return True


def build_zip() -> Path:
    meta = validate_metadata()
    version = meta["version"].strip()
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    zip_path = DIST_DIR / f"{TOP_FOLDER}_{version}.zip"

    files_added = 0
    total_raw_bytes = 0
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(PLUGIN_DIR.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(PLUGIN_DIR)
            if not should_include(rel):
                continue
            arcname = f"{TOP_FOLDER}/{rel.as_posix()}"
            zf.write(path, arcname)
            files_added += 1
            total_raw_bytes += path.stat().st_size

    # Verificación posterior del archivo ZIP generado
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        if f"{TOP_FOLDER}/metadata.txt" not in names:
            raise RuntimeError("metadata.txt ausente en el ZIP")
        if f"{TOP_FOLDER}/__init__.py" not in names:
            raise RuntimeError("__init__.py ausente en el ZIP")
        bad = [n for n in names if "__pycache__" in n or n.endswith(".pyc")]
        if bad:
            raise RuntimeError(f"Archivos compilados encontrados en ZIP: {bad[:5]}")

    print(f"[OK] Paquete QGIS generado: {zip_path}")
    print(f"     Versión: {version} | Archivos: {files_added}")
    print(
        f"     Tamaño sin comprimir: {total_raw_bytes / 1024:.1f} KB | "
        f"ZIP final: {zip_path.stat().st_size / 1024:.1f} KB"
    )
    return zip_path


if __name__ == "__main__":
    try:
        build_zip()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
