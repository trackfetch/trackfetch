# SPDX-License-Identifier: GPL-3.0-or-later
import ast
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
PACKAGE = SRC / "trackfetch"


def _imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)

        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")

            if not node.module:
                modules.extend(alias.name for alias in node.names)

    return modules


def _protected_files():
    files = [
        PACKAGE / "__init__.py",
        PACKAGE / "cli.py",
        PACKAGE / "cli_options.py",
    ]

    for directory in (
        "core",
        "audio",
        "metadata",
        "providers",
        "tagging",
        "config_pkg",
    ):
        files.extend((PACKAGE / directory).rglob("*.py"))

    return [path for path in files if "__pycache__" not in path.parts]


def test_bridge_and_mcp_are_not_imported_by_cli_core_or_domains():
    for path in _protected_files():
        for module in _imported_modules(path):
            tail = module.split(".")[-1]
            assert tail not in {"bridge", "mcp_server"}, f"{path} imports {module}"


def test_bridge_does_not_import_mcp_server():
    for module in _imported_modules(PACKAGE / "bridge.py"):
        assert module.split(".")[-1] != "mcp_server"


def test_mcp_server_only_imports_bridge_from_package():
    tree = ast.parse((PACKAGE / "mcp_server.py").read_text(encoding="utf-8"))

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""

            if node.level == 0 and module.startswith("trackfetch"):
                assert module == "trackfetch.bridge"

            elif node.level > 0:
                if module:
                    assert module == "bridge", f"unexpected relative import: {module}"
                else:
                    assert [alias.name for alias in node.names] == ["bridge"]


def test_importing_cli_does_not_load_bridge_or_mcp_server():
    code = (
        "import sys\n"
        "import trackfetch\n"
        "import trackfetch.cli\n"
        "import trackfetch.core.runner\n"
        "import trackfetch.core.pipeline\n"
        "assert 'trackfetch.bridge' not in sys.modules\n"
        "assert 'trackfetch.mcp_server' not in sys.modules\n"
    )
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = f"{SRC}{os.pathsep}{existing}" if existing else str(SRC)
    subprocess.run([sys.executable, "-c", code], env=env, check=True)
