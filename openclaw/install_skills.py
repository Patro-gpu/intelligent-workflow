#!/usr/bin/env python3
"""OpenClaw / WorkBuddy 跨平台一键同步 4 个个人 Skill 脚本。

兼容 Windows（PowerShell / CMD）与 macOS / Linux，仅使用标准库 `pathlib` 与 `shutil`。

示例：
    python openclaw/install_skills.py --target ./tmp_openclaw_skills --dry-run
    python openclaw/install_skills.py --target ~/.openclaw/skills --force
"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
from typing import List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_ROOT = REPO_ROOT / "skills"

SKILL_DIRS: List[str] = [
    "skill_1_data_profiler",
    "skill_2_stat_mcp",
    "skill_3_claim_planner",
    "skill_4_evidence_auditor",
]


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
        description="Sync all 4 Shuzheng Audit skills to an OpenClaw or WorkBuddy skills directory."
    )
    parser.add_argument(
        "--target",
        required=True,
        help="Target OpenClaw or WorkBuddy skills directory (e.g. ~/.openclaw/skills)",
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
    actions = sync_skills(
        args.target,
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
