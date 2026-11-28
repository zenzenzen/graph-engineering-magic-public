"""Record the human decision for the headline in a copy of the campaign example."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


WORKSPACE_ID = "campaign-demo"
DECISION_PATH = "review/decision.md"
HEADLINE_PATH = "deliverables/headline.md"
DECISIONS = {"approve": "Approved", "request-changes": "Changes requested"}


def record_review(
    root: Path, reviewer: str, decision: str, reason: str, *, accept_draft_update: bool
) -> None:
    fixture = Path(__file__).resolve().parent / "workspace"
    if root == fixture:
        raise ValueError("Copy the campaign workspace before recording a decision.")

    validation = subprocess.run(
        [
            "graph-engineering-magic",
            "--workspace",
            str(root),
            "--workspace-id",
            WORKSPACE_ID,
            "validate",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if validation.returncode:
        report = json.loads(validation.stdout)
        if (
            not accept_draft_update
            or report.get("outdated") != {"artifact.headline": "stale"}
            or any(
                report.get(field)
                for field in (
                    "mandatory_conflicts",
                    "unverified_mandatory",
                    "outdated_relationships",
                )
            )
        ):
            validation.check_returncode()

    records_path = root / ".gem/records.json"
    decision_path = root / DECISION_PATH
    original_records = records_path.read_bytes()
    original_decision = decision_path.read_bytes()
    records = json.loads(original_records)
    nodes = {node["id"]: node for node in records["nodes"]}
    reviewed_draft = nodes["artifact.headline"]
    review_record = nodes["gate.human-review"]
    if (
        reviewed_draft["path"] != HEADLINE_PATH
        or review_record["path"] != DECISION_PATH
    ):
        raise ValueError("Use the bundled campaign draft and decision files.")
    headline = (root / HEADLINE_PATH).read_bytes()
    digest = sha256(headline).hexdigest()
    if digest != reviewed_draft["sha256"] and not accept_draft_update:
        raise ValueError(
            "The draft changed. Review the exact draft before accepting the update."
        )
    date = datetime.now(timezone.utc).isoformat(timespec="seconds")
    note = (
        f"# Human review\n\nDecision: {DECISIONS[decision]}\n"
        f"Reviewer: {reviewer}\nReviewed at: {date}\n"
        f"Draft SHA-256: {digest}\n\nReason: {reason}\n"
    )
    reviewed_draft["sha256"] = digest
    review_record["sha256"] = sha256(note.encode("utf-8")).hexdigest()
    with TemporaryDirectory(prefix=".campaign-review-", dir=root) as temporary:
        work = Path(temporary)
        (work / "decision.md").write_text(note, encoding="utf-8")
        (work / "records.json").write_text(
            json.dumps(records, indent=2) + "\n", encoding="utf-8"
        )
        (work / "previous.md").write_bytes(original_decision)
        if (
            records_path.read_bytes() != original_records
            or decision_path.read_bytes() != original_decision
            or (root / HEADLINE_PATH).read_bytes() != headline
        ):
            raise ValueError("The campaign changed during review. Open a fresh brief.")
        (work / "decision.md").replace(decision_path)
        try:
            (work / "records.json").replace(records_path)
        except OSError:
            if decision_path.read_bytes() == note.encode("utf-8"):
                (work / "previous.md").replace(decision_path)
            raise
    print(f"{DECISIONS[decision]}. Recorded the decision in {DECISION_PATH}.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--decision", choices=DECISIONS, required=True)
    parser.add_argument("--reason", required=True)
    parser.add_argument(
        "--review-draft-update",
        action="store_true",
        help="Record a decision for a revised headline after reviewing its current text",
    )
    args = parser.parse_args()
    for name in ("reviewer", "reason"):
        value = getattr(args, name)
        if not value.strip() or "\n" in value or "\r" in value:
            parser.error(f"--{name} requires one non-empty line")
    try:
        record_review(
            args.workspace.resolve(),
            args.reviewer,
            args.decision,
            args.reason,
            accept_draft_update=args.review_draft_update,
        )
    except subprocess.CalledProcessError as error:
        parser.exit(
            2, f"Review the stale inputs before recording a decision.\n{error.stdout}"
        )
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"Could not record the review: {error}\n")


if __name__ == "__main__":
    main()
