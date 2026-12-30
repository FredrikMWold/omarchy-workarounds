# Workarounds

An [Omarchy](https://omarchy.org) plugin that keeps track of problems on your
machine, the local fixes you applied, and whether upstream has solved them yet.

- Follows linked GitHub issues, pull requests and package versions, and notifies
  you when something changes.
- Records what a fix changed and how to undo it, and flags fixes whose files were
  edited later or that may no longer be needed.
- Hands a problem to your coding agent to investigate, fix or review.

## Install

```sh
omarchy plugin add https://github.com/FredrikMWold/omarchy-workarounds --enable
```

Open **Workarounds** from the app launcher. GitHub checks use the `gh` CLI.

To let coding agents use it, install the skill and the `workarounds` command:

```sh
/usr/bin/python3 -B ~/.config/omarchy/plugins/fredrik.workarounds/launcher.py --agents
```

## Investigating a problem

New problems default to **This computer only**. Turn on **Share investigation**
in the editor, or pass `"scope": "shared"` to `add` or `update`. Review the
title, notes, links, research and package thresholds first: those fields travel
to other computers. Changes to them are shared in both directions. The fix,
its targets, history, trial and resolution belong to this computer. A second
computer sees the same investigation without assuming a fix is installed.

Turn sharing off (`"scope": "local"`) to keep the investigation here and
remove it from the shared registry. Deleting or unsharing an investigation
does not uninstall anything or discard another computer's local rollback steps.

**Save & investigate** asks the agent to look up the original diagnosis,
upstream and distribution reports. **Investigate** is also available on
active fixes. A refresh, a pasted link or an agent progress message does not
count as research. Before activating a fix, record the investigation in the
editor or use the CLI:

```sh
workarounds research ID <<'JSON'
{"outcome":"matched","summary":"Checked the vendor tracker and distro patches. Only the other distro has a patch.","roles":{"vendor/tool#12":"upstream","other/packages#34":"downstream","community/forum#56":"related"}}
JSON
```

Roles merge with existing links. Only **Upstream** counts toward merge,
release and review signals. Existing unclassified links stay monitored but
do not imply a fix. Use `none` with a search summary if nothing matched,
or `incomplete` if blocked. Changing the link set requires another review.

For ongoing discovery, enter a public GitHub query in the editor or use
`update ID` with `{"search":"repo:owner/project suspend"}`. This machine
sends only that query to GitHub search during manual and enabled daily
checks. Clear it to stop. Up to ten recently updated public results appear
under **Upstream**. View, dismiss or track them; a suggestion is not verified
evidence and tracking does not subscribe. Queries and results stay in the
local cache, separate from the recorded investigation.

## Tracking an existing fix

Open a problem and choose **More → Record existing fix** to have an agent
document a change that is already installed. For a dedicated insertion-only
Git commit, the CLI can capture the affected files and check just the inserted
blocks, even after they move. Repeat `--commit ROOT SHA` across repositories:

```sh
workarounds fix ID --commit /path/to/repo abc1234 <<'JSON'
{"change":"Exclude the bar from the panel mask","rollback":"Remove only the added mask override","verify":"Switch panels with one click"}
JSON
```

Use only trusted repositories and non-secret files. This stores commit and
parent IDs and block fingerprints, not the patch text. Files must be regular
text files up to 1 MiB. Edits inside a block require review; edits elsewhere
do not. Intact blocks do not prove the workaround still works. Nothing is
automatically reverted. For other changes use `fix --help`.

## Persistence and retirement

`workarounds providers ID` suggests existing mise declarations from installed
plugin Git origins and package ownership with a matching PKGBUILD receipt.
Inspect the suggestions, then record the confirmed resources using `update ID`
or `fix ID`. Both accept a `persistence` array, for example:

```json
{"persistence":[{"resource":"pkgbuild:owner/repo","package":"sleep-fix"}]}
```

The check looks for each resource across the active global mise configs,
not the Mise panel. It never runs bootstrap. Older references are migrated
without retaining profile names. An absent declaration, missing package or changed target
needs review. `--mode` monitors file permissions separately from `--hash`.

**Rollback preview** shows the recorded procedure. The interactive agent
checks current targets, overlapping fixes and provider ownership before asking
for approval. After actual disablement, `trial ID --removed` records a pending
test. `restore ID --verified` records a verified restoration; `resolve ID
--verified` records success without the workaround. None executes instructions
from a record.

## Monitoring

Checks inspect recent GitHub maintainer activity and compare merged commits
against the ten most recent GitHub releases, excluding drafts and prereleases.
An included tag proves ancestry, not the first fixed version or a working fix.
The agent verifies the distribution package threshold separately. Repository
versions come from local pacman sync databases (which may be stale); live
versions are shown for Hyprland and identifiable running kernels only.
With daily checks enabled, pacman transactions trigger a debounced local
recheck, with a package database timestamp fallback. The calendar button
enables a weekly digest. Mute and snooze affect this machine only.

Interactive agent actions use Omarchy's default agent. `report ID` records
progress, requests for input and completion. **Summarize upstream** optionally
uses Copilot CLI in the background with tools disabled. It sends only cached
public GitHub titles, references, classifications and status, never local notes or file contents.
Automatic summaries require separate per-problem consent and use account
credits. They pause when muted or when daily checks are off.

## Keys

Arrows or `hjkl` move, `Enter` opens, `Left` or `Escape` goes back.
`/` searches including resolved problems, `N` adds, `E` edits, `R` refreshes
and `Ctrl+Enter` saves. **Save & investigate** hands the saved problem to an
agent. GitHub-linked pull requests can be tracked without subscribing.
`workarounds open ID`, `open --new` and `open --search` are available for
launcher shortcuts. Pasting a GitHub issue or PR URL into the title captures
its reference. Drafts stay local; the most recent deletion is undoable for
24 hours. Explicit discard clears the draft.

## Data

Everything is in `~/.local/state/omarchy/workarounds/`. Track individual files,
not the directory. No mise plugin or provider is required.

- `shared.json`: sync between computers for shared investigations.
- `registry.json`: keep a separate version per computer. Holds local records,
  local details for shared investigations (keyed by ID), and the daily check preference.
- `cache.json`: never sync. Includes drafts, activity, search queries, observed
  versions, notification preferences and undo data. Locks and the temporary
  `.transfer` recovery file also stay local.

With daily checks enabled, the plugin refreshes
GitHub and package data in the background after saving and when due.
With checks disabled, refresh manually. Following a thread is always explicit.

## Test

```sh
python3 -m unittest
```
