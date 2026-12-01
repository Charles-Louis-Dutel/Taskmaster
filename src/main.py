import argparse
import sys

from config import ConfigError, load_config


def main() -> int:
    parser = argparse.ArgumentParser(prog="Taskmaster", description="Taskmaster: Process supervisor")
    parser.add_argument("config", help="Path to the configuration file")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1

    print(config)
    return 0


if __name__ == "__main__":
    sys.exit(main())