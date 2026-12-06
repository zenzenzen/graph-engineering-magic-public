# Graph Engineering Magic

![Graph Engineering Magic: Give coding agents the current project rules.](.github/branding/banner.jpg)

Bring the team’s project rules into the next agent session. GEM builds a shared brief for a saved task from files your team has chosen and reviewed, in the folders you already use. When a file changes, GEM shows which recorded decisions and checks depend on it.

The CLI runs locally on macOS and Linux with Python 3.12+ and uses the standard library.

## How GEM works

```mermaid
flowchart TD
    A["Choose and review project files"] --> B["Open a saved task"]
    B --> C{"Are the required sources current and reviewed?"}
    C -->|Yes| D["Get a short brief with sources and reasons"]
    C -->|No| E["See what needs review"]
    E --> B
    F["A source file changes"] --> G["See what depends on it"]
```

Keep briefs, decisions, and checks with the people who maintain them. GEM follows the links you record between enrolled files.

### Task and handoff states

This diagram describes command outcomes. GEM checks the workspace and sources each time a command runs.

```mermaid
stateDiagram-v2
    [*] --> Draft: Preview and apply workspace setup
    Draft --> Review: Review sources and record dependencies
    Review --> Ready: Compile succeeds
    Review --> Blocked: Required evidence is stale, missing, unreviewed, conflicting, or over budget
    Ready --> Blocked: Recompile after a required source changes
    Blocked --> Review: Inspect blockers and affected records
    Ready --> HandoffSaved: Save a request and next step
    HandoffSaved --> Resumed: Resume with matching graph and source pins
    HandoffSaved --> HandoffBlocked: Resume detects changed evidence or pins
    HandoffBlocked --> Review: Review changes and save a new handoff
```

A ready packet means the configured context passed GEM's checks. It can include a review decision that is still pending. The handoff keeps a local next-step note and source pins, and resume recompiles the request before returning the note. Review the original files and use `graph impact` to inspect the recorded dependents after a change.

### Intent and test coverage

A request can preserve an objective as text, name a task record, and require specific enrolled paths. A team can record requirements, acceptance criteria, and test instructions in source files, then link them to a task with reviewed graph relationships. GEM brings the linked files into a task packet and can show which recorded checks need review when a requirement changes.

GEM selects optional context using word matching and graph links. It does not create vector embeddings, translate intent into test assertions, run tests, or judge whether an output fulfills the original intent. Write acceptance criteria and executable tests separately, run them against the output, and review their results. Impact coverage is limited to the sources and relationships the project has enrolled.

## Install

Use Git and uv on macOS or Linux. uv can provide Python 3.12 for the CLI. Keep the checkout where you install it, since the skill links back to it. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

```sh
git clone https://github.com/zenzenzen/graph-engineering-magic-public.git "$HOME/graph-engineering-magic"
cd "$HOME/graph-engineering-magic"
uv tool install --python 3.12 .
graph-engineering-magic --version
```

If the last command is missing, run `uv tool update-shell` and open a new terminal.

From the checkout, install the skill for **Claude Code**.

```sh
uv run --no-project --python 3.12 scripts/install_skill.py --skills-dir "$HOME/.claude/skills" --apply
```

For **Codex**, run the installer against the Codex skills directory.

```sh
uv run --no-project --python 3.12 scripts/install_skill.py --skills-dir "$HOME/.codex/skills" --apply
```

Use `/gem` in a new Claude Code session or `$gem` in a new Codex chat. Omit `--apply` to preview the skill links. Use `--replace-icm` if you want the installer to back up an existing ICM skill and put the GEM alias in its place. RubyGems keeps its existing `gem` executable.

## Try a campaign review

Start with a fictional campaign whose brief, brand rules, draft headline, and review decision live in separate folders. The saved `campaign-review` task already has reviewed sources. Open it in Claude Code, record your decision, and check what happens to a handoff when someone revises the copy. [Run the campaign quickstart](examples/campaign/README.md)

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

Choose a plan file outside the project. Review its inventory and expected writes. A plan belongs to the root where it was made. Existing ICM sources retain their original paths.

## Enroll your own project

Choose the first task you want every session to handle the same way. For example, a campaign review needs its brief, brand rules, draft, and the human review decision. Keep each in its usual folder and add its path to GEM.

`init --dry-run` previews a new workspace. Its starting inventory includes root `README.md` and `AGENTS.md` when present. `init --apply` creates it. Add nested documents, `CLAUDE.md`, or other project files explicitly. The [campaign example](examples/campaign/workspace/) shows the source paths and how one task depends on them.

GEM imports documents as drafts. Pick the task, open its authoritative sources and curate the records needed to perform it. Add exact source paths to `.gem/workspace.json`. Record a stable ID, kind, title, path, reviewed SHA-256 and status in `.gem/records.json`. Put unconditional policy IDs in the workspace's `mandatory` list. A relationship points from the dependent to a prerequisite. Its evidence path must have a verified record or an explicit reviewed digest. `graph build` writes a disposable index under `.gem/.local/`. Keep project evidence, context records and handoffs out of public Git unless intentionally sharing reviewed synthetic examples. A `.gitignore` does not untrack files already committed. The JSON contracts describe the record format. [Workspace schema](schemas/workspace.schema.json) · [Record schema](schemas/records.schema.json)

After a source changes, inspect the original diff and run `graph impact`. Verify whether the dependent still holds before updating its digest. Missing edges leave gaps in impact coverage. A ready packet covers the configured task and corpus. The host remains responsible for operating-system permissions, live connector identity and approvals.

## Rollback

`migrate rollback --apply` checks managed file hashes before undoing a migration. A conflict indicates intervening work that needs reconciliation. Preserve reviewed records before removing an enrolled workspace.

To restore each host's previous skill entry, run the installer with `--undo --apply` and the same skills directory. If the host's personal instructions were updated separately, restore that routing instruction too. Remove the CLI with `uv tool uninstall graph-engineering-magic`.

## Recover a moved checkout

From the new checkout, preview a repair with the old absolute path.

```sh
uv run --no-project --python 3.12 scripts/install_skill.py \
  --skills-dir "$HOME/.claude/skills" --relocated-from /path/to/old/checkout
```

Add `--apply` to repair the dangling links. Use `"$HOME/.codex/skills"` for Codex. To uninstall after a move, add `--undo --apply` to the same command to remove the old links and restore the ICM backup when present.

## Development

```sh
uv sync --python 3.12 --locked
uv run ruff check .
uv run mypy src
uv run pytest -q
```

The controlled comparison includes direct retrieval, the local ICM implementation and GEM. Its fixtures measure source selection and preparation costs. The implementation roadmap keeps external execution, automated memory promotion and live connector actions outside the compiler. [Research and design decisions](docs/research.md) · [Benchmark and reproduction instructions](benchmarks/README.md)
