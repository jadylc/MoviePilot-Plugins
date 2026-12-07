#!/usr/bin/env python3
"""校验 V3 插件的导入边界。

V3 插件只能使用宿主稳定 SDK 与既有公开入口，不得新增旧导入路径
（``app.core`` / ``app.helper`` / ``app.utils``）、宿主 ORM 模型、裸会话工厂，
也不得改写 ``sys.path`` 或跨插件导入。

该脚本不依赖 MoviePilot 后端源码，可直接在插件仓 CI 中运行。
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
V3_ROOT = REPO_ROOT / "plugins.v3"

# 禁止使用的旧导入前缀，新 V3 插件不得新增
FORBIDDEN_PREFIXES = (
    "app.core.",
    "app.helper.",
    "app.utils.",
    "app.sdk._legacy",
)

# 禁止直接访问的宿主 ORM 模型与裸会话工厂
FORBIDDEN_MODULES = (
    "app.db.models",
    "app.sdk._legacy",
)

FORBIDDEN_SYMBOLS = {
    "SessionFactory",
    "AsyncSessionFactory",
    "ScopedSession",
}

# 跨插件导入前缀
OTHER_PLUGIN_PREFIX = "app.plugins."


def _python_files(plugin_dir: Path) -> list[Path]:
    """返回插件目录下的 Python 文件。"""
    return sorted(path for path in plugin_dir.rglob("*.py") if "__pycache__" not in path.parts)


def _imports(tree: ast.AST) -> list[tuple[int, str, list[str]]]:
    """收集导入语句，返回行号、模块与符号列表。"""
    found: list[tuple[int, str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append((node.lineno, alias.name, []))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = [alias.name for alias in node.names]
            found.append((node.lineno, module, names))
    return found


def _mutates_sys_path(node: ast.AST) -> bool:
    """识别 sys.path.append/insert/extend 与对 sys.path 的赋值。"""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        target = node.func.value
        if (
            node.func.attr in {"append", "insert", "extend"}
            and isinstance(target, ast.Attribute)
            and target.attr == "path"
            and isinstance(target.value, ast.Name)
            and target.value.id == "sys"
        ):
            return True
    if isinstance(node, (ast.Assign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "path"
                and isinstance(target.value, ast.Name)
                and target.value.id == "sys"
            ):
                return True
    return False


def scan_plugin(plugin_dir: Path) -> list[str]:
    """扫描单个插件目录，返回违规说明列表。"""
    violations: list[str] = []
    plugin_id = plugin_dir.name
    for path in _python_files(plugin_dir):
        relative = path.relative_to(REPO_ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        except SyntaxError as exc:
            violations.append(f"{relative}:{exc.lineno or 0} 无法解析：{exc.msg}")
            continue
        for line, module, names in _imports(tree):
            if module.startswith(FORBIDDEN_PREFIXES):
                violations.append(f"{relative}:{line} 使用旧导入路径 {module}，请改用 app.sdk 下的稳定入口")
            if module in FORBIDDEN_MODULES or module.startswith("app.db.models."):
                violations.append(f"{relative}:{line} 导入宿主 ORM 模型 {module}，请改用 Oper、Chain 或 SDK")
            for name in names:
                if name in FORBIDDEN_SYMBOLS:
                    violations.append(f"{relative}:{line} 导入裸会话工厂 {name}，请改用公共事务装饰器")
            if module.startswith(OTHER_PLUGIN_PREFIX):
                remainder = module[len(OTHER_PLUGIN_PREFIX):]
                if not remainder.startswith(plugin_id):
                    violations.append(f"{relative}:{line} 跨插件导入 {module}")
        for node in ast.walk(tree):
            if _mutates_sys_path(node):
                violations.append(f"{relative}:{getattr(node, 'lineno', 0)} 改写 sys.path")
    return violations


def scan_repository() -> list[str]:
    """扫描仓库内全部 V3 插件。"""
    violations: list[str] = []
    if not V3_ROOT.is_dir():
        return violations
    for plugin_dir in sorted(V3_ROOT.iterdir()):
        if not plugin_dir.is_dir():
            continue
        violations.extend(scan_plugin(plugin_dir))
    return violations


def main() -> int:
    """执行门禁，全部通过返回 0。"""
    violations = scan_repository()
    if violations:
        print("V3 插件导入边界门禁失败：", file=sys.stderr)
        for item in violations:
            print(f"- {item}", file=sys.stderr)
        return 1
    print("V3 插件导入边界门禁通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
