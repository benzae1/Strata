import os
import subprocess
import sys
import tempfile
from pathlib import Path

CHECKS = [
    ("pytest", [sys.executable, "-m", "pytest"]),
    ("ruff", [sys.executable, "-m", "ruff", "check", "."]),
    ("mypy", [sys.executable, "-m", "mypy", "strata"]),
]


def packaging_smoke_test() -> bool:
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        dist_dir = temp_path / "dist"
        test_env = temp_path / "wheel-test"

        build_result = subprocess.run(
            [sys.executable, "-m", "build", "--outdir", str(dist_dir)],
            check=False,
        )
        if build_result.returncode != 0:
            return False

        wheels = list(dist_dir.glob("*.whl"))
        if len(wheels) != 1:
            return False

        venv_result = subprocess.run(
            [sys.executable, "-m", "venv", str(test_env)],
            check=False,
        )
        if venv_result.returncode != 0:
            return False

        if os.name == "nt":
            python = test_env / "Scripts" / "python.exe"
            strata = test_env / "Scripts" / "strata.exe"
        else:
            python = test_env / "bin" / "python"
            strata = test_env / "bin" / "strata"

        install_result = subprocess.run(
            [str(python), "-m", "pip", "install", str(wheels[0])],
            check=False,
        )
        if install_result.returncode != 0:
            return False

        import_result = subprocess.run(
            [str(python), "-I", "-c", "import strata"],
            check=False,
        )
        if import_result.returncode != 0:
            return False

        help_result = subprocess.run(
            [str(strata), "--help"],
            check=False,
        )
        return help_result.returncode == 0


def main() -> int:
    failed = []

    for name, command in CHECKS:
        print(f"\n=== {name} ===")
        result = subprocess.run(command, check=False)

        if result.returncode != 0:
            failed.append(name)

    print("\n=== packaging ===")
    if not packaging_smoke_test():
        failed.append("packaging")

    if failed:
        print(f"\nFailed checks: {', '.join(failed)}")
        return 1

    print("\nAll checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())