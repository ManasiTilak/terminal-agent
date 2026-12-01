import csv
import math
import sys


def parse(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def main(path):
    values, skipped = [], 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            value = parse(row.get("value"))
            if value is None:
                skipped += 1
            else:
                values.append(value)
    average = f"{sum(values) / len(values):.2f}" if values else "n/a"
    print(f"average={average} skipped={skipped}")


if __name__ == "__main__":
    main(sys.argv[1])
