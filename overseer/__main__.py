"""Entry point for python -m overseer.

This allows the CLI to be run without the console-script shebang, making it
portable to any machine that has the package installed (e.g. via pipx or pip).
"""
from overseer.cli import main
import sys

if __name__ == "__main__":
    sys.exit(main())
