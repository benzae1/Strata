"""Windows-friendly installer for editable Strata development setup."""

from __future__ import annotations

import argparse
import ctypes
import os
import subprocess
import sys
import sysconfig
from collections.abc import Sequence
from pathlib import Path

if sys.platform == "win32":
    import winreg


def user_scripts_dir() -> Path:
    """Return the current user's Python scripts directory."""

    return Path(sysconfig.get_path("scripts", scheme=f"{os.name}_user")).resolve()


def editable_install_target(*, extras: Sequence[str]) -> str:
    """Return the editable-install target string for pip."""

    normalized = [extra.strip() for extra in extras if extra.strip()]
    if not normalized:
        return "."
    return f".[{','.join(normalized)}]"


def install_editable(*, repo_root: Path, extras: Sequence[str]) -> None:
    """Run a user-scoped editable install for the repo."""

    target = editable_install_target(extras=extras)
    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--user", "-e", target],
        cwd=repo_root,
        check=True,
    )


def ensure_user_path_contains(path_entry: Path) -> bool:
    """Persist the given entry in the current user's PATH on Windows."""

    if sys.platform == "win32":
        normalized_entry = str(path_entry)
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            "Environment",
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        ) as key:
            try:
                current_value, value_type = winreg.QueryValueEx(key, "Path")
            except FileNotFoundError:
                current_value = ""
                value_type = winreg.REG_EXPAND_SZ

            current_parts = [part for part in str(current_value).split(";") if part]
            normalized_parts = {part.casefold() for part in current_parts}
            if normalized_entry.casefold() in normalized_parts:
                return False

            updated_parts = current_parts + [normalized_entry]
            winreg.SetValueEx(
                key,
                "Path",
                0,
                value_type,
                ";".join(updated_parts),
            )

        _broadcast_environment_change()
        return True
    else:
        raise RuntimeError("Windows PATH persistence is only supported on Windows.")


def _broadcast_environment_change() -> None:
    """Notify Windows that environment variables changed."""

    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, 0)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m strata.install.windows",
        description=(
            "Install Strata in editable --user mode on Windows and add the user "
            "Scripts directory to PATH."
        ),
    )
    parser.add_argument(
        "--extras",
        default="",
        help="Comma-separated extras to install, for example llm-openai or dev,llm-openai.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the Windows installer."""

    if os.name != "nt":
        print("This installer only supports Windows.", file=sys.stderr)
        return 1

    parser = _build_parser()
    args = parser.parse_args(argv)
    extras = [item for item in args.extras.split(",") if item.strip()]
    repo_root = Path(__file__).resolve().parents[2]

    install_editable(repo_root=repo_root, extras=extras)
    scripts_dir = user_scripts_dir()
    added = ensure_user_path_contains(scripts_dir)

    print(f"Editable install complete: {repo_root}")
    print(f"User scripts directory: {scripts_dir}")
    if added:
        print("Added the user scripts directory to your persistent PATH.")
    else:
        print("User scripts directory already present in your persistent PATH.")
    print("Open a new cmd.exe window to pick up the persisted PATH change.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
