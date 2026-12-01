import argparse
import re
from collections import Counter


def words(text):
    return re.findall(r"[A-Za-z']+", text)


def positive_int(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return n


def main(argv=None):
    parser = argparse.ArgumentParser(description="Count words in a text file.")
    parser.add_argument("path")
    parser.add_argument("--top", type=positive_int)
    args = parser.parse_args(argv)
    with open(args.path, encoding="utf-8") as fh:
        text = fh.read()
    if args.top is None:
        print(len(words(text)))
        return
    counts = Counter(w.lower() for w in words(text))
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    for word, count in ranked[: args.top]:
        print(word, count)


if __name__ == "__main__":
    main()
