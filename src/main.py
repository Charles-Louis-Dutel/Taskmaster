import argparse
import sys

from time import sleep

from src.config import ConfigError, load_config
from src.supervisor import Supervisor


def main() -> int:
    parser = argparse.ArgumentParser(prog="Taskmaster", description="Taskmaster: Process supervisor")
    parser.add_argument("config", help="Path to the configuration file")
    args = parser.parse_args()

    try:
        config = load_config(args.config)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1

    supervisor = Supervisor(config)

    try:
        supervisor.start_all()

        while True:
            supervisor.update()
            sleep(0.1)
    except KeyboardInterrupt:
        print("\nStopping Taskmaster...")
    finally:
        supervisor.shutdown()

    return 0


if __name__ == "__main__":
    sys.exit(main())