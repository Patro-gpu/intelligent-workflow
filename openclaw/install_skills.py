#!/usr/bin/env python3
"""OpenClaw / WorkBuddy 跨平台一键同步 4 个标准 Agent Skill 脚本。

遵循 Agent Skills 开放规范（https://agentskills.io/specification）：
- 源目录统一位于 `.agents/skills/<skill-name>/`，保证目录名与 SKILL.md 的 `name` 严格一致；
- 同步前自动校验 `name` 正则（小写字母/数字/连字符）、目录名一致性、标准 Frontmatter 键与行数上限；
- 兼容 Windows（PowerShell / CMD）与 macOS / Linux，使用 Python 标准库和 PyYAML。

示例：
    python openclaw/install_skills.py --dry-run
    python openclaw/install_skills.py --target ~/.openclaw/skills
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import shutil
from typing import Dict, List, Tuple

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / ".agents" / "skills"

SKILL_DIRS: List[str] = [
    "shuzheng-data-profiler",
    "shuzheng-stat-mcp",
    "shuzheng-claim-planner",
    "shuzheng-evidence-auditor",
]

ALLOWED_FRONTMATTER_KEYS = frozenset(
    {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
)
SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SKILL_MD_LINES = 500


def parse_skill_frontmatter(skill_md: Path) -> Tuple[Dict[str, object], int]:
    """解析并校验 SKILL.md 的 YAML Frontmatter 与开放规范约束。"""
    text = skill_md.read_text(encoding="utf-8")
    lines = text.splitlines()
    if len(lines) > MAX_SKILL_MD_LINES:
        raise ValueError(f"{skill_md} exceeds {MAX_SKILL_MD_LINES} lines ({len(lines)})")
    if not text.startswith("---\n"):
        raise ValueError(f"{skill_md} must start with YAML frontmatter '---'")
    parts = text.split("\n---\n", 1)
    if len(parts) != 2:
        raise ValueError(f"{skill_md} is missing closing YAML frontmatter delimiter '---'")
    frontmatter = yaml.safe_load(parts[0][4:])
    if not isinstance(frontmatter, dict):
        raise ValueError(f"{skill_md} YAML frontmatter must be a mapping")
    unknown_keys = set(frontmatter.keys()) - ALLOWED_FRONTMATTER_KEYS
    if unknown_keys:
        raise ValueError(f"{skill_md} contains non-standard frontmatter keys: {sorted(unknown_keys)}")
    name = frontmatter.get("name")
    desc = frontmatter.get("description")
    if not isinstance(name, str) or not (1 <= len(name) <= 64) or not SKILL_NAME_PATTERN.fullmatch(name):
        raise ValueError(f"{skill_md} has invalid Agent Skills name: {name!r}")
    if name != skill_md.parent.name:
        raise ValueError(f"{skill_md} name {name!r} must match directory name {skill_md.parent.name!r}")
    if not isinstance(desc, str) or not desc.strip():
        raise ValueError(f"{skill_md} must define a non-empty description")
    return frontmatter, len(lines)


def _ignore_patterns(_dir: str, names: List[str]) -> List[str]:
    ignored: List[str] = []
    for name in names:
        if name in ("__pycache__", ".pytest_cache", ".DS_Store") or name.endswith((".pyc", ".pyo")):
            ignored.append(name)
    return ignored


def discover_skill_sources() -> List[Tuple[str, Path]]:
    found: List[Tuple[str, Path]] = []
    for name in SKILL_DIRS:
        src = SKILLS_ROOT / name
        skill_md = src / "SKILL.md"
        if not src.is_dir():
            raise FileNotFoundError(f"Missing skill directory: {src}")
        if not skill_md.is_file():
            raise FileNotFoundError(f"Missing required SKILL.md in: {src}")
        parse_skill_frontmatter(skill_md)
        found.append((name, src))
    return found


def sync_skills(
    target_dir: str | Path,
    *,
    dry_run: bool = False,
    force: bool = False,
    mode: str = "copy",
) -> List[dict]:
    """将 4 个标准 Skill 目录同步到目标 OpenClaw / WorkBuddy skills 目录。"""
    target_root = Path(target_dir).expanduser().resolve()
    sources = discover_skill_sources()
    actions: List[dict] = []

    if not dry_run:
        target_root.mkdir(parents=True, exist_ok=True)

    for skill_name, src_path in sources:
        dest_path = target_root / skill_name
        exists = dest_path.exists() or dest_path.is_symlink()

        if exists and not force:
            actions.append(
                {
                    "skill": skill_name,
                    "source": str(src_path),
                    "target": str(dest_path),
                    "mode": mode,
                    "action": "skip_exists",
                }
            )
            continue

        action_label = f"{'dry_run_' if dry_run else ''}{'overwrite_' if exists else ''}{mode}"
        actions.append(
            {
                "skill": skill_name,
                "source": str(src_path),
                "target": str(dest_path),
                "mode": mode,
                "action": action_label,
            }
        )

        if dry_run:
            continue

        if exists:
            if dest_path.is_symlink() or dest_path.is_file():
                dest_path.unlink()
            else:
                shutil.rmtree(dest_path)

        if mode == "symlink":
            dest_path.symlink_to(src_path, target_is_directory=True)
        else:
            shutil.copytree(src_path, dest_path, ignore=_ignore_patterns)

    return actions


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync all 4 Agent Skills Open Spec Shuzheng Audit skills to OpenClaw or WorkBuddy."
    )
    parser.add_argument(
        "--target",
        help="Required for installation. Dry runs default to ~/.openclaw/skills.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned sync operations without writing to disk",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing skill directories at target",
    )
    parser.add_argument(
        "--mode",
        choices=["copy", "symlink"],
        default="copy",
        help="Sync mode: copy (default, best for Windows) or symlink",
    )

    args = parser.parse_args(argv)
    if not args.target and not args.dry_run:
        parser.error("--target is required for installation")
    actions = sync_skills(
        args.target or "~/.openclaw/skills",
        dry_run=args.dry_run,
        force=args.force,
        mode=args.mode,
    )
    mode_tag = "[DRY-RUN] " if args.dry_run else ""
    print(f"{mode_tag}Shuzheng Audit Skill Sync Plan ({len(actions)} skills):")
    for item in actions:
        print(f"  - {item['skill']}: {item['action']} -> {item['target']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
