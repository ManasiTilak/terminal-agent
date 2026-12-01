import csv

COLUMNS = ["id", "name", "note"]


def export_csv(rows, path):
    """Write dict rows to ``path`` as CSV with a header row."""
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow([row[c] for c in COLUMNS])
