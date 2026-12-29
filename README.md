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

## Keys

Arrows or `hjkl` move, `Enter` opens, `Left` or `Escape` goes back.

## Data

Everything is in `~/.local/state/omarchy/workarounds/`. `registry.json` holds your
records and can be synced. `cache.json` is specific to one machine.

## Test

```sh
python3 -m unittest
```
