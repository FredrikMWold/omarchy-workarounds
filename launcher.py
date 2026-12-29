"""Install the Workarounds desktop entry without taking over a user launcher."""

from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


TEMPLATE = Path(__file__).with_name("fredrik.workarounds.desktop")
MARKER = b"X-Fredrik-Workarounds-Managed=true"


def install(destination):
    contents = TEMPLATE.read_bytes()
    if MARKER not in contents.splitlines():
        raise ValueError("Missing launcher ownership marker")
    if destination.is_symlink():
        return
    if destination.exists():
        if not destination.is_file():
            return
        existing = destination.read_bytes()
        # Only adopt the exact, unmodified desktop entry shipped with v1.1.
        legacy = contents.removesuffix(b"TryExec=omarchy-shell\n" + MARKER + b"\n")
        if existing == contents or (existing != legacy and MARKER not in existing.splitlines()):
            return
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(contents)
            output.flush()
            temp.chmod(0o644)
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    install(Path(sys.argv[1]))
