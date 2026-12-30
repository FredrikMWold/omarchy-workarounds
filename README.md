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

## Keys

Arrows or `hjkl` move, `Enter` opens, `Left` or `Escape` goes back.
`/` searches including resolved problems, `N` adds, `E` edits, `R` refreshes
and `Ctrl+Enter` saves. **Save & investigate** hands the saved problem to an
agent. GitHub-linked pull requests can be tracked without subscribing.

## Data

Everything is in `~/.local/state/omarchy/workarounds/`. `registry.json` holds your
records and can be tracked with a profile-specific dotfile manager. Keep
`cache.json` and locks local. No mise plugin or provider is required.
Panel saves are local. With daily checks enabled, the plugin refreshes
GitHub and package data in the background after saving and when due.
With checks disabled, refresh manually. Following a thread is always explicit.

## Test

```sh
python3 -m unittest
```
