# Review a campaign in Claude Code

Stillwell is a fictional bottle brand. The goal is to review a launch headline against the brand rules, record your decision, and give the next session a specific step to pick up. The sample already has a saved GEM route, so you can see a brief before setting up your own workspace.

| Folder | What the team keeps there |
| --- | --- |
| `campaigns/spring-launch/` | Brief, audience, and review task |
| `brand/` | Facts the copy can claim |
| `deliverables/` | The draft the reviewer will see |
| `review/` | The human decision and the draft it covers |

`.gem/` holds the paths, reviewed versions, and relationships for the saved task. Keep the project files in the folders your team already uses. Start a real campaign by choosing the brief, rules, draft, and approval records to enroll. [Set up a project](../../README.md#enroll-your-own-project)

## Open a brief

[Install GEM for Claude Code](../../README.md#install). Run these commands from the GEM checkout. They copy the sample into a folder you can keep using across sessions.

```sh
gem_checkout="$PWD"
campaign="$(mktemp -d "${TMPDIR:-/tmp}/gem-campaign.XXXXXX")"
cp -R examples/campaign/workspace/. "$campaign/"
printf 'Campaign folder %s\n' "$campaign"

campaign_gem() {
  graph-engineering-magic --workspace "$campaign" --workspace-id campaign-demo "$@"
}
campaign_gem context compile --route campaign-review --markdown
```

The brief includes the campaign, the claims, the draft, and the pending decision. `Readiness: ready` means the task can use these reviewed source files. The human decision is recorded in `review/decision.md`.

Open Claude Code in the campaign folder.

```sh
(cd "$campaign" && claude)
```

Paste this into Claude Code.

> /gem Use workspace campaign-demo and the campaign-review route. Show me the draft headline, the brand facts it relies on, and the current review decision. Wait for me to review the copy.

In Codex, use `$gem` with the same prompt and folder.

## Record your decision

Read the headline and claims. Return to the terminal that created the sample. If you approve the exact draft, replace the example name and reason with your own.

```sh
uv run --no-project --python 3.12 "$gem_checkout/examples/campaign/record_review.py" \
  --workspace "$campaign" --reviewer "Morgan Lee" --decision approve \
  --reason "The headline uses the reviewed capacity and material."
campaign_gem context compile --route campaign-review --markdown
```

Use `--decision request-changes` to ask for a revision. The helper records your decision, reason, and the headline's fingerprint in the review file, then updates its GEM record. In a team folder, enter a decision only after the responsible reviewer makes it.

## Hand off and test a stale draft

Save a note for the next session.

```sh
campaign_gem handoff save --key release-review \
  --request "$campaign/.gem/requests/campaign-review.json" \
  --next-step "Read the human decision and identify what the campaign owner needs next."
(cd "$campaign" && claude)
```

In the fresh Claude Code session, ask for the saved handoff.

> /gem Resume the release-review handoff in workspace campaign-demo. Tell me the next step and the decision on the draft.

The terminal equivalent is `campaign_gem handoff resume --key release-review`. Save and resume in the same checkout. For a colleague in another checkout, share the rendered brief and your next-step note through your normal review channel.

Return to the terminal and append a change to the sample headline.

```sh
printf '\nProposed revision: A stainless steel bottle to carry every day.\n' \
  >> "$campaign/deliverables/headline.md"
campaign_gem handoff resume --key release-review
campaign_gem context compile --route campaign-review --markdown
```

Both commands report that the draft needs a new review. The blocked brief identifies the changed file and withholds its new text. Open the current `deliverables/headline.md` and review it against the brand claims. Record your new decision with the command above, adding `--review-draft-update`. Compile the brief again and use a new key for the new handoff.
