#!/usr/bin/env python3
"""Link GEM into one host and preserve the previous ICM entry for rollback."""

import argparse
import os
from pathlib import Path


SOURCE = Path(__file__).resolve().parents[1] / "skills" / "gem"


def link_exists(path: Path) -> bool:
    return os.path.lexists(path)


def install(skills: Path, *, apply: bool, replace_icm: bool, undo: bool) -> str:
    target = skills / "gem"
    old = skills / "icm"
    backup = skills.parent / "gem-backups" / "icm"
    owned = target.is_symlink() and target.resolve() == SOURCE
    if link_exists(target) and not owned:
        raise ValueError(f"Occupied GEM entry: {target}")
    if undo:
        if link_exists(backup) and link_exists(old):
            raise ValueError(f"Occupied ICM restore path: {old}")
        if apply:
            if link_exists(backup):
                backup.rename(old)
            if owned:
                target.unlink()
        return (
            f"Restore ICM from {backup} if present and remove the GEM link at {target}."
        )
    if not (SOURCE / "SKILL.md").is_file():
        raise ValueError(f"Missing skill at {SOURCE}")
    archive = replace_icm and link_exists(old)
    if archive and link_exists(backup):
        raise ValueError(f"Occupied ICM backup: {backup}")
    if apply:
        skills.mkdir(parents=True, exist_ok=True)
        if not owned:
            target.symlink_to(SOURCE, target_is_directory=True)
        if archive:
            try:
                backup.parent.mkdir(mode=0o700, exist_ok=True)
                old.rename(backup)
            except OSError:
                if not owned:
                    target.unlink()
                raise
    action = f"Link {target} to {SOURCE}."
    if archive:
        action += f" Archive ICM at {backup}."
    return action


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, required=True)
    parser.add_argument("--replace-icm", action="store_true")
    parser.add_argument("--undo", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        message = install(
            args.skills_dir.expanduser().absolute(),
            apply=args.apply,
            replace_icm=args.replace_icm,
            undo=args.undo,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(("Applied. " if args.apply else "Preview. ") + message)


if __name__ == "__main__":
    main()
