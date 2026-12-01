import configparser


def load_settings(path="config.ini"):
    parser = configparser.ConfigParser()
    parser.read(path)
    return {section: dict(parser[section]) for section in parser.sections()}


if __name__ == "__main__":
    print(load_settings())
