import argparse
import re


def words(text):
    return re.findall(r"[A-Za-z']+", text)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Count words in a text file.")
    parser.add_argument("path")
    args = parser.parse_args(argv)
    with open(args.path, encoding="utf-8") as fh:
        text = fh.read()
    print(len(words(text)))


if __name__ == "__main__":
    main()
