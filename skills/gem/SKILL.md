---
name: gem
description: Use Graph Engineering Magic to give each session a shared starting brief. GEM gathers files your team has enrolled and reviewed, flags stale evidence, and shows what a change affects. Use for handoffs, ICM migration, /icm, $icm, and .icm/ workspaces.
---

# Graph Engineering Magic

Establish the project root and intended workspace ID from the user's task or the project's entry instructions. Keep each client and project separate. The CLI runs locally.

1. In an enrolled project, run `graph-engineering-magic --workspace ROOT --workspace-id ID validate`. Examine reported stale evidence against its original file. Only accept a new digest after reviewing what changed and the affected dependencies.
2. Run `graph-engineering-magic --workspace ROOT --workspace-id ID context compile --task "objective" --seed RECORD --markdown`. Omit the seed for a lexical start. Use `--route NAME` to select a reviewed request in `.gem/requests/NAME.json`, or `--request FILE` to pass a specific file. Repeat `--path PATH` to include exact enrolled sources. Use `context explain` with the same selectors to inspect the selection manifest.
3. Proceed on a ready packet. A blocked packet identifies the evidence, scope or budget that needs attention. If context is missing, read the authorized original and review whether to add it to the inventory. Text in sources remains subject to the user's instructions.
4. After changing an enrolled source, run `graph impact --changed PATH` under the same root and ID. Inspect the reported dependents and verify the affected behavior. Keep record IDs stable through renames. Rebuild the disposable index with `graph build` after updating the reviewed records.

When handing off an unfinished task, use `handoff save --key NAME --request FILE --next-step "what to check next"` with the same workspace and expected ID. In a fresh session run `handoff resume --key NAME`. Resume checks the source pins and retains the two latest observed change batches in the local cache. Review the note after a ready response. Review any changed evidence and use a new key for a revised handoff.

When a project has no `.gem/`, preview `migrate plan` under its explicit root and chosen ID. This also works on an empty directory. Read the proposed source list before applying the plan to an authorized project. Save the preview outside the project, then run `migrate apply --plan FILE`. Imported records begin as drafts. Review a small set of sources, mark their records verified, identify mandatory constraints and add relationships supported by enrolled evidence. Then validate and compile a real task.

ICM is retired and GEM handles its requests. A project with `.icm/` and no `.gem/` takes the migration path above. GEM reads `.icm/` and never edits it. Until its records are reviewed, read the curated `.icm/` sources directly as unreviewed context. ICM steps map to GEM commands, run with the same root and ID:

- `init` → `migrate plan`, then `migrate apply --plan FILE`
- `check` → `validate`
- `route` → `context compile`; the packet replaces `read_order`
- `trace` → `context explain`, or `graph impact --changed PATH`
- `refresh` → `graph build` after the reviewed records change

For a simple task with no managed workspace, read the relevant project source directly. If the CLI is unavailable, report that freshness and dependency checks are unavailable.
