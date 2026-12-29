"""Install the desktop entry and opt-in agent files without taking over user files."""

from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


TEMPLATE = Path(__file__).with_name("fredrik.workarounds.desktop")
MARKER = b"X-Fredrik-Workarounds-Managed=true"
SKILL_MARKER = b"<!-- Managed by fredrik.workarounds -->"
CLI_MARKER = b"# Managed by fredrik.workarounds"


def install(destination, template=TEMPLATE, marker=MARKER, mode=0o644):
    contents = template.read_bytes()
    if marker not in contents.splitlines():
        raise ValueError("Missing ownership marker")
    if destination.is_symlink():
        return False
    if destination.exists():
        if not destination.is_file():
            return False
        existing = destination.read_bytes()
        if existing == contents:
            return True
        # Only adopt the exact, unmodified desktop entry shipped with v1.1.
        legacy = marker == MARKER and existing == contents.removesuffix(b"TryExec=omarchy-shell\n" + MARKER + b"\n")
        if not legacy and marker not in existing.splitlines():
            return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(contents)
            output.flush()
            temp.chmod(mode)
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)
    return True


def agents(home, opt_in=False):
    skill = home / ".agents/skills/omarchy-workarounds/SKILL.md"
    cli = home / ".local/bin/workarounds"
    if not opt_in and not skill.exists():
        return
    if skill.parent.is_symlink() or not install(skill, TEMPLATE.parent / "skills/omarchy-workarounds/SKILL.md", SKILL_MARKER):
        raise SystemExit("Existing Workarounds skill is not managed by the plugin")
    if not install(cli, TEMPLATE.parent / "workarounds", CLI_MARKER, 0o755):
        raise SystemExit("Existing workarounds command is not managed by the plugin")


if __name__ == "__main__":
    opt_in = sys.argv[1] == "--agents"
    if not opt_in:
        install(Path(sys.argv[1]))
    agents(Path.home(), opt_in)
