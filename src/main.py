import argparse
import sys
from _thread import LockType
from functools import partial
from os.path import abspath
from threading import Event, Lock, Thread

from src.config import ConfigError, load_config
from src.shell import TaskmasterShell
from src.supervisor import Supervisor


def monitor_loop(supervisor: Supervisor, lock: LockType, stop_event: Event, interval: float = 0.1) -> None:
    while not stop_event.is_set():
        with lock:
            supervisor.update()
        stop_event.wait(interval)


def reload_config(supervisor: Supervisor, lock: LockType, config_path: str) -> None:
    new_config = load_config(config_path)
    with lock:
        supervisor.apply_config(new_config)


def main() -> int:
    parser = argparse.ArgumentParser(prog="Taskmaster", description="Taskmaster: Process supervisor")
    parser.add_argument("config", help="Path to the configuration file")
    args = parser.parse_args()
    config_path = abspath(args.config)

    try:
        config = load_config(config_path)
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1

    supervisor = Supervisor(config)
    lock = Lock()
    reload_callback = partial(reload_config, supervisor, lock, config_path)
    stop_event = Event()
    taskmaster_shell = TaskmasterShell(supervisor, lock, reload_callback)
    monitor_thread = Thread(
        target=monitor_loop,
        args=(supervisor, lock, stop_event),
        name="taskmaster-monitor"
    )

    try:
        supervisor.start_all()
        monitor_thread.start()
        taskmaster_shell.cmdloop()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nStopping Taskmaster...")
        stop_event.set()
        if monitor_thread.is_alive():
            monitor_thread.join()
        supervisor.shutdown()


    return 0


if __name__ == "__main__":
    sys.exit(main())