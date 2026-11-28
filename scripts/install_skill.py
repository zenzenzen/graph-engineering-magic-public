#!/usr/bin/env python3
"""Link GEM and its ICM alias into one host and preserve a previous ICM entry."""

from __future__ import annotations

import argparse
import fcntl
import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path


SKILLS = Path(__file__).resolve().parents[1] / "skills"
SOURCE = SKILLS / "gem"
ALIAS = SKILLS / "icm"


def link_exists(path: Path) -> bool:
    return os.path.lexists(path)


def installed_link(path: Path, source: Path) -> Path | None:
    if not path.is_symlink():
        return None
    destination = path.readlink()
    try:
        return destination if (path.parent / destination).resolve() == source else None
    except (OSError, RuntimeError):
        return None


def relocated_link(path: Path, previous_source: Path | None) -> Path | None:
    if (
        previous_source is not None
        and path.is_symlink()
        and path.readlink() == previous_source
        and not path.exists()
    ):
        return previous_source
    return None


def remove_link(path: Path, destination: Path, *, dangling: bool = False) -> None:
    if (
        not path.is_symlink()
        or path.readlink() != destination
        or (dangling and path.exists())
    ):
        raise FileExistsError(f"Skill link changed during installation: {path}")
    path.unlink()


def restore_link(path: Path, destination: Path) -> None:
    if not link_exists(path):
        path.symlink_to(destination, target_is_directory=True)


def remove_created_link(path: Path, destination: Path) -> None:
    if path.is_symlink() and path.readlink() == destination:
        path.unlink()


def move_to_empty(source: Path, destination: Path) -> None:
    if link_exists(destination):
        raise FileExistsError(f"Occupied skill path: {destination}")
    source.rename(destination)


@contextmanager
def lock_skills(skills: Path, *, apply: bool, undo: bool) -> Iterator[None]:
    if not apply or (undo and not skills.exists()):
        yield
        return
    skills.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(skills, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def install(
    skills: Path,
    *,
    apply: bool,
    replace_icm: bool,
    undo: bool,
    relocated_from: Path | None = None,
) -> str:
    previous_skills = (
        relocated_from.expanduser().resolve() / "skills" if relocated_from else None
    )
    with lock_skills(skills, apply=apply, undo=undo):
        return update_links(
            skills,
            apply=apply,
            replace_icm=replace_icm,
            undo=undo,
            previous_skills=previous_skills,
        )


def update_links(
    skills: Path,
    *,
    apply: bool,
    replace_icm: bool,
    undo: bool,
    previous_skills: Path | None,
) -> str:
    target = skills / "gem"
    old = skills / "icm"
    backup = skills.parent / "gem-backups" / "icm"
    owned = installed_link(target, SOURCE)
    alias_owned = installed_link(old, ALIAS)
    previous_gem = relocated_link(
        target, previous_skills / "gem" if previous_skills else None
    )
    previous_alias = relocated_link(
        old, previous_skills / "icm" if previous_skills else None
    )
    if link_exists(target) and not (owned or previous_gem):
        raise ValueError(f"Occupied GEM entry: {target}")
    foreign = link_exists(old) and not (alias_owned or previous_alias)
    if undo:
        if link_exists(backup) and foreign:
            raise ValueError(f"Occupied ICM restore path: {old}")
        if apply:
            with ExitStack() as rollback:
                if gem_destination := (previous_gem or owned):
                    remove_link(
                        target, gem_destination, dangling=previous_gem is not None
                    )
                    rollback.callback(restore_link, target, gem_destination)
                if alias_destination := (previous_alias or alias_owned):
                    remove_link(
                        old, alias_destination, dangling=previous_alias is not None
                    )
                    rollback.callback(restore_link, old, alias_destination)
                if link_exists(backup):
                    move_to_empty(backup, old)
                rollback.pop_all()
        return (
            f"Remove the GEM link at {target} and the ICM alias at {old}, "
            f"then restore ICM from {backup} if present."
        )
    for skill in (SOURCE, ALIAS):
        if not (skill / "SKILL.md").is_file():
            raise ValueError(f"Missing skill at {skill}")
    archive = replace_icm and foreign
    if archive and link_exists(backup):
        raise ValueError(f"Occupied ICM backup: {backup}")
    link_alias = not alias_owned and (archive or not foreign)
    if apply:
        with ExitStack() as rollback:
            if previous_gem:
                remove_link(target, previous_gem, dangling=True)
                rollback.callback(restore_link, target, previous_gem)
            if not owned:
                target.symlink_to(SOURCE, target_is_directory=True)
                rollback.callback(remove_created_link, target, SOURCE)
            if archive:
                backup.parent.mkdir(mode=0o700, exist_ok=True)
                move_to_empty(old, backup)
                rollback.callback(move_to_empty, backup, old)
            if previous_alias:
                remove_link(old, previous_alias, dangling=True)
                rollback.callback(restore_link, old, previous_alias)
            if link_alias:
                old.symlink_to(ALIAS, target_is_directory=True)
            rollback.pop_all()
    action = f"Link {target} to {SOURCE}."
    if archive:
        action += f" Archive ICM at {backup}."
    if link_alias:
        action += f" Link {old} to {ALIAS}."
    elif foreign:
        action += (
            f" Keep the existing ICM entry at {old}. Use --replace-icm to swap it."
        )
    return action


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-dir", type=Path, required=True)
    parser.add_argument("--replace-icm", action="store_true")
    parser.add_argument(
        "--relocated-from",
        type=Path,
        metavar="OLD_CHECKOUT",
        help="recover dangling links to this checkout's old location",
    )
    parser.add_argument("--undo", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        message = install(
            args.skills_dir.expanduser().absolute(),
            apply=args.apply,
            replace_icm=args.replace_icm,
            undo=args.undo,
            relocated_from=args.relocated_from,
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(("Applied. " if args.apply else "Preview. ") + message)


if __name__ == "__main__":
    main()
