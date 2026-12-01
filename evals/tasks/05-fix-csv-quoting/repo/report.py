COLUMNS = ["id", "name", "note"]


def export_csv(rows, path):
    """Write dict rows to ``path`` as CSV with a header row."""
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(",".join(COLUMNS) + "\n")
        for row in rows:
            fh.write(",".join(str(row[c]) for c in COLUMNS) + "\n")
