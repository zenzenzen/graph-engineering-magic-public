# Graph Engineering Magic

Project rules can change between sessions. GEM builds a short brief from reviewed files, flags stale evidence, and shows which decisions or checks a source change affects. It rechecks the sources before returning a saved handoff.

The CLI runs locally on macOS and Linux with Python 3.12+ and uses the standard library.

## How GEM works

```mermaid
flowchart TD
    A["Give GEM a task and a project"] --> B["Find the project files that matter"]
    B --> C{"Are the required sources current and reviewed?"}
    C -->|Yes| D["Get a short brief with sources and reasons"]
    C -->|No| E["See what needs review"]
    E --> B
    F["A source file changes"] --> G["See what depends on it"]
```

For example, before changing how an app saves data, GEM can gather the save rules and test instructions. If a rule changes, GEM can show which decisions or checks depend on it.

## Install

Run from a checkout you intend to keep. The CLI is installed into an isolated environment. The host entries link back to this checkout's skill.

```sh
uv tool install --python 3.12 .
python3 scripts/install_skill.py --skills-dir "$HOME/.codex/skills" --apply
python3 scripts/install_skill.py --skills-dir "$HOME/.claude/skills" --apply
graph-engineering-magic --version
```

Omit `--apply` to preview host changes. By default the installer leaves any existing ICM entry alone. If you explicitly add `--replace-icm`, the installer backs it up under `gem-backups/icm`. When no other ICM entry is present, the installer also links `icm`, a retired-ICM alias that forwards `/icm` and `$icm` to GEM. Use `$gem` in a new Codex chat or `/gem` in Claude Code. RubyGems keeps its existing `gem` executable.

## Use a project

Set the root and independently expected workspace ID for the intended project. Project instructions can name a saved request or relevant seed record.

```sh
graph-engineering-magic --workspace "$project" --workspace-id "$id" validate
graph-engineering-magic --workspace "$project" --workspace-id "$id" context compile --request "$request" --markdown
graph-engineering-magic --workspace "$project" --workspace-id "$id" context explain --request "$request"
graph-engineering-magic --workspace "$project" --workspace-id "$id" graph impact --changed docs/requirement.md
```

For an ad hoc objective, use `context compile --task "Review the settlement change" --seed task.settlement`. Add `--path docs/settlement.md` to require an exact enrolled source. Repeat `--path` for more files.

For a recurring task, save a request under `.gem/requests/<name>.json` and use `context compile --route <name>` or `context explain --route <name>` with the expected workspace ID. Use up to 64 lowercase letters, digits, hyphens or underscores, starting with a letter or digit. A route uses the same request format as `--request`. It can specify the task record, required paths and context budget. CLI paths are added to any paths in the saved request.

JSON is the default output. The manifest gives each selected record's source, digest, freshness and reason for inclusion. Compilation hashes enrolled sources on each invocation. A blocked result exits with code 2. Inspect its diagnostics before taking action. The compiler estimates context size as UTF-8 bytes divided by four. A model's tokenizer can give a different count.

Validation, context and graph passes, and handoff resume update `.gem/.local/source-changes.json` when the workspace cache is writable. GEM keeps the two latest observed change batches, with paths and before-and-after hashes. Repeated passes on identical source bytes add no entry. Review stale required evidence before proceeding.

### Try a disposable workspace

```sh
project="$(mktemp -d)"
printf '# Example
One fictional reference document.
' > "$project/README.md"
graph-engineering-magic --workspace "$project" --workspace-id example migrate plan
```

The preview lists which files would be enrolled. It writes nothing to the project. To exercise a complete synthetic graph with reviewed sources, run the benchmark below.

### Continue in another session

When a ready task has unfinished work, supply a short note and a new key.

```sh
graph-engineering-magic --workspace "$project" --workspace-id "$id" handoff save --key first-review --request "$request" --next-step "Check the remaining acceptance case."
graph-engineering-magic --workspace "$project" --workspace-id "$id" handoff resume --key first-review
```

GEM stores the request, selected source hashes and the note in a private, project-local file. Resume recompiles the task in the current checkout and checks its pins before returning the note. A changed graph revision blocks resumption, including changes elsewhere in the enrolled corpus. Reusing the same key and contents is safe. Choose a new key for a revised note. The receipt records where to continue. Completion of the underlying work still needs its own verification. The integrity checksum assumes a trusted local writer.

## Start with an existing ICM workspace

```sh
graph-engineering-magic --workspace "$project" --workspace-id "$id" migrate plan > "$plan"
graph-engineering-magic --workspace "$project" --workspace-id "$id" migrate apply --plan "$plan"
```

Choose a plan file outside the project. Review its inventory and expected writes. A plan belongs to the root where it was made. For a new directory, `init --dry-run` previews a minimal workspace. `init --apply` creates it. Existing ICM sources retain their original paths.

GEM imports documents as drafts. Pick the task, open its authoritative sources and curate the records needed to perform it. Add exact source paths to `.gem/workspace.json`. Record a stable ID, kind, title, path, reviewed SHA-256 and status in `.gem/records.json`. Put unconditional policy IDs in the workspace's `mandatory` list. A relationship points from the dependent to a prerequisite. Its evidence path must have a verified record or an explicit reviewed digest. `graph build` writes a disposable index under `.gem/.local/`. Keep project evidence, context records and handoffs out of public Git unless intentionally sharing reviewed synthetic examples. A `.gitignore` does not untrack files already committed. The JSON contracts describe the record format. [Workspace schema](schemas/workspace.schema.json) · [Record schema](schemas/records.schema.json)

After a source changes, inspect the original diff and run `graph impact`. Verify whether the dependent still holds before updating its digest. Missing edges leave gaps in impact coverage. A ready packet covers the configured task and corpus. The host remains responsible for operating-system permissions, live connector identity and approvals.

## Rollback

`migrate rollback --apply` checks managed file hashes before undoing a migration. A conflict indicates intervening work that needs reconciliation. Preserve reviewed records before removing an enrolled workspace.

To restore each host's previous skill entry, run the installer with `--undo --apply` and the same skills directory. If the host's personal instructions were updated separately, restore that routing instruction too. Remove the CLI with `uv tool uninstall graph-engineering-magic`.

## Development

```sh
uv sync --python 3.12 --locked
uv run ruff check .
uv run mypy src
uv run pytest -q
```

The controlled comparison includes direct retrieval, the local ICM implementation and GEM. Its fixtures measure source selection and preparation costs. The implementation roadmap keeps external execution, automated memory promotion and live connector actions outside the compiler. [Research and design decisions](docs/research.md) · [Benchmark and reproduction instructions](benchmarks/README.md)
