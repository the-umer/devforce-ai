"""Exit 0 when every requirement in the given file is already installed in the sandbox."""

import re
import sys
from importlib.metadata import PackageNotFoundError, version

try:
    from packaging.requirements import InvalidRequirement, Requirement
except ImportError:
    sys.exit(2)

missing = []
for line in open(sys.argv[1], encoding="utf-8"):
    line = re.sub(r"(^|\s)#.*$", "", line).strip()
    if not line:
        continue
    if line.startswith("-"):
        missing.append(line)
        continue
    try:
        requirement = Requirement(line)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        if not requirement.specifier.contains(version(requirement.name), prereleases=True):
            missing.append(line)
    except (InvalidRequirement, PackageNotFoundError):
        missing.append(line)
print("\n".join(missing))
sys.exit(1 if missing else 0)
