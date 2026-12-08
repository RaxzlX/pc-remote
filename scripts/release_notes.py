"""Print the CHANGELOG.md section for a version: python scripts/release_notes.py 1.2.3"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main(version):
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as fh:
        text = fh.read()
    match = re.search(r"^## \[?%s\]?[^\n]*\n(.*?)(?=^## |\Z)" % re.escape(version),
                      text, re.M | re.S)
    if not match or not match.group(1).strip():
        sys.exit("CHANGELOG.md has no entry for %s" % version)
    print(match.group(1).strip())


if __name__ == "__main__":
    main(sys.argv[1].lstrip("v"))
