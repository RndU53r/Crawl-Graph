"""Run the bundled linkgraph package. Nothing is installed and nothing is downloaded."""
import sys
from pathlib import Path

MINIMUM = (3, 11, 5)


def main():
    # Kept readable by old interpreters, so they can report the problem.
    if sys.version_info < MINIMUM:
        sys.stdout.write('{"ok": false, "error": "old_python", "summary": "Python 3.11.5 or newer '
                         'is needed; this is %d.%d.%d."}\n' % sys.version_info[:3])
        return 1
    sys.dont_write_bytecode = True      # the skill folder stays as it was installed
    sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
    from linkgraph.cli import main as run

    return run()


if __name__ == "__main__":
    sys.exit(main())
