"""Install only the local ticket bridge, preserving any standalone workbook adapter."""
from pathlib import Path
import os
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent
NAME = "shuzheng-excel-audit"


def install():
    folder = Path.home() / ".workbuddy/skills" / NAME
    if folder.resolve() != folder:
        raise ValueError("Redirected skill directory")
    scripts = folder / "scripts"
    if scripts.is_symlink():
        raise ValueError("Redirected scripts directory")
    scripts.mkdir(mode=0o700, parents=True, exist_ok=True)
    doc = (SOURCE / NAME / "SKILL.md").read_text(encoding="utf8")
    if (scripts / "audit").is_file():
        doc += ("\n普通工作簿仅限已登记的 workspace/inputs 目录。普通入口用法为 "
                "`~/.workbuddy/skills/shuzheng-excel-audit/scripts/audit '绝对路径' '工作表' "
                "'指标:分组' '指标:分组:分层'`。不要将此入口用于带编号的测试包。\n")
    files = {
        scripts / "repository": str(SOURCE.parent),
        scripts / "python": sys.executable,
        scripts / "ticket": (SOURCE / NAME / "scripts/ticket").read_text(encoding="utf8"),
        folder / "SKILL.md": doc,
    }
    for dst, text in files.items():
        with tempfile.NamedTemporaryFile("w", dir=dst.parent, delete=False, encoding="utf8") as f:
            f.write(text)
        os.chmod(f.name, 0o700 if dst.name == "ticket" else 0o600)
        os.replace(f.name, dst)
    print(folder)


if __name__ == "__main__":
    install()
