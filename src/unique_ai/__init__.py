from pathlib import Path
import runpy


def main() -> None:
    current_path = Path.cwd().resolve()
    project_root = next(
        (
            path
            for path in [current_path, *current_path.parents]
            if (path / "main.py").is_file() and (path / "pyproject.toml").is_file()
        ),
        None,
    )
    if project_root is None:
        raise FileNotFoundError(
            "Run unique-ai from inside the project directory so main.py can be found."
        )
    runpy.run_path(str(project_root / "main.py"), run_name="__main__")
