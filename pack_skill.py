"""Export HealthM skills from an explicit allowlist. Never scan project data."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
SKILLS = ROOT / ".agents" / "skills"


def build(destination, skill="meal-tracker"):
    if skill not in ("meal-tracker", "health-report"):
        raise ValueError("未知技能")
    folder = SKILLS / skill
    files = {name: folder / name for name in ("SKILL.md", "agents/openai.yaml")}
    if skill == "meal-tracker":
        files["references/commands.md"] = folder / "references/commands.md"
    else:
        for name in ("health_report.py", "health_report.css"):
            files["scripts/" + name] = ROOT / name
    files["scripts/healthm.py"] = ROOT / "healthm.py"
    with ZipFile(destination, "w", compression=ZIP_DEFLATED) as bundle:
        for name, path in files.items():
            if path.resolve() != path:
                raise ValueError(f"打包路径不能包含符号链接：{name}")
            bundle.write(path, skill + "/" + name)


if __name__ == "__main__":
    for name in ("meal-tracker", "health-report"):
        build(ROOT / (name + ".zip"), name)
