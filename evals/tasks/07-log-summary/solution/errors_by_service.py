import json
import re
from collections import Counter
from pathlib import Path

LINE = re.compile(r"^\S+\s+(\w+)\s+([^:\s]+):")


def main():
    counts = Counter()
    for line in Path("logs/app.log").read_text(encoding="utf-8").splitlines():
        m = LINE.match(line)
        if m and m.group(1) == "ERROR":
            counts[m.group(2)] += 1
    print(json.dumps(dict(sorted(counts.items()))))


if __name__ == "__main__":
    main()
