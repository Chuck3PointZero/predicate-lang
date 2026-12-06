# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Voicegap Inc. and Predicate contributors

"""python -m linda serve …   run a server
python -m linda keys …    manage the key table
python -m linda test      run the space's .pred tests"""
import sys


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd, rest = argv[0], argv[1:]
    if cmd == "serve":
        from .server import main as serve
        serve(rest)
    elif cmd == "keys":
        from .keys import main as keys
        keys(rest)
    elif cmd == "test":
        from predicate.__main__ import main as predicate
        from .server import SPACE_PROJECT
        predicate(["test", SPACE_PROJECT] + rest)
    else:
        sys.exit(f"unknown command {cmd!r}; try: serve, keys, test")


if __name__ == "__main__":
    main()
