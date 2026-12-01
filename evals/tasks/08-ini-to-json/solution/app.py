import json


def load_settings(path="settings.json"):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


if __name__ == "__main__":
    print(load_settings())
