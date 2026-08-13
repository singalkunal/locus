"""Keep the logical backend planes separate under the single locus namespace."""

from __future__ import annotations

import ast
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1] / "src" / "locus"
ALLOWED_LOCUS_DEPENDENCIES = {
    "contracts": {"locus.contracts"},
    "data_plane": {"locus.contracts", "locus.data_plane"},
    "control_plane": {
        "locus.contracts",
        "locus.data_plane",
        "locus.control_plane",
    },
    "context_plane": {
        "locus.contracts",
        "locus.control_plane",
        "locus.context_plane",
    },
    "transports": {
        "locus.contracts",
        "locus.transports",
    },
    "integration": {
        "locus.contracts",
        "locus.data_plane",
        "locus.control_plane",
        "locus.context_plane",
        "locus.transports",
        "locus.integration",
    },
    "cli": {
        "locus.contracts",
        "locus.data_plane",
        "locus.control_plane",
        "locus.context_plane",
        "locus.transports",
        "locus.integration",
        "locus.cli",
    },
}


def locus_imports(path: Path) -> set[str]:
    imports: set[str] = set()
    tree = ast.parse(path.read_text(), filename=str(path))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        for name in names:
            if name == "locus" or name.startswith("locus."):
                imports.add(".".join(name.split(".")[:2]))
    return imports


def test_plane_dependency_direction() -> None:
    for plane, allowed in ALLOWED_LOCUS_DEPENDENCIES.items():
        for path in (SOURCE_ROOT / plane).rglob("*.py"):
            assert locus_imports(path) <= allowed, path


def test_only_one_top_level_source_package() -> None:
    source_root = SOURCE_ROOT.parent
    packages = sorted(path.name for path in source_root.iterdir() if path.is_dir())
    assert packages == ["locus"]


def test_lower_planes_and_transports_remain_integration_free() -> None:
    lower_planes = (
        "contracts",
        "data_plane",
        "control_plane",
        "context_plane",
        "transports",
    )
    for plane in lower_planes:
        for path in (SOURCE_ROOT / plane).rglob("*.py"):
            assert "locus.integration" not in locus_imports(path), path
