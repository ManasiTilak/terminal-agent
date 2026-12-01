import csv
import sys


def main(path):
    with open(path, newline="", encoding="utf-8") as fh:
        values = [float(row["value"]) for row in csv.DictReader(fh)]
    print(f"average={sum(values) / len(values):.2f}")


if __name__ == "__main__":
    main(sys.argv[1])
