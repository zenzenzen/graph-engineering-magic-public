#!/usr/bin/env python3
"""Link GEM and its ICM alias into one host and preserve a previous ICM entry."""

import argparse
import os
from pathlib import Path


SKILLS = Path(__file__).resolve().parents[1] / "skills"
SOURCE = SKILLS / "gem"
ALIAS = SKILLS / "icm"


def link_exists(path: Path) -> bool:
    return os.path.lexists(path)


def points_to(path: Path, source: Path) -> bool:
    return path.is_symlink() and path.resolve() == source


def install(skills: Path, *, apply: bool, replace_icm: bool, undo: bool) -> str:
    target = skills / "gem"
    old = skills / "icm"
    backup = skills.parent / "gem-backups" / "icm"
    owned = points_to(target, SOURCE)
    alias_owned = points_to(old, ALIAS)
    if link_exists(target) and not owned:
        raise ValueError(f"Occupied GEM entry: {target}")
    if undo:
        if link_exists(backup) and link_exists(old) and not alias_owned:
            raise ValueError(f"Occupied ICM restore path: {old}")
        if apply:
            if alias_owned:
                old.unlink()
            if link_exists(backup):
                backup.rename(old)
            if owned:
                target.unlink()
        return (
            f"Remove the GEM link at {target} and the ICM alias at {old}, "
            f"then restore ICM from {backup} if present."
        )
    for skill in (SOURCE, ALIAS):
        if not (skill / "SKILL.md").is_file():
            raise ValueError(f"Missing skill at {skill}")
    foreign = link_exists(old) and not alias_owned
    archive = replace_icm and foreign
    if archive and link_exists(backup):
        raise ValueError(f"Occupied ICM backup: {backup}")
    link_alias = not alias_owned and (archive or not foreign)
    if apply:
        skills.mkdir(parents=True, exist_ok=True)
        archived = False
        target_created = False
        try:
            if not owned:
                target.symlink_to(SOURCE, target_is_directory=True)
                target_created = True
            if archive:
                backup.parent.mkdir(mode=0o700, exist_ok=True)
                old.rename(backup)
                archived = True
            if link_alias:
                old.symlink_to(ALIAS, target_is_directory=True)
        except OSError:
            if archived and not link_exists(old):
                backup.rename(old)
            if target_created and points_to(target, SOURCE):
                target.unlink()
            raise
    action = f"Link {target} to {SOURCE}."
    if archive:
        action += f" Archive ICM at {backup}."
    if link_alias:
        action += f" Link {old} to {ALIAS}."
    elif foreign:
        action += f" Keep the existing ICM entry at {old}; --replace-icm swaps in the alias."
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
