import argparse
import logging
import os
import signal
import sys
from _thread import LockType
from collections.abc import Callable
from functools import partial
from os.path import abspath
from threading import Event, Lock, Thread

from src.config import ConfigError, load_config
from src.logging_setup import close_logging, configure_logging
from src.shell import TaskmasterShell
from src.signal import ShutdownRequested, SignalState, handle_sighup, handle_sigterm
from src.supervisor import Supervisor

logger = logging.getLogger(__name__)

def monitor_loop(supervisor: Supervisor, lock: LockType,
    stop_event: Event, interval: float = 0.1, signal_state: SignalState | None = None,
    reload_callback: Callable[[], None] | None = None) -> None:
    try:
        while not stop_event.is_set():
            if (signal_state is not None and reload_callback is not None
                and signal_state.reload_requested):
                signal_state.reload_requested = False
                logger.info("Configuration reload requested via SIGHUP")
                try:
                    reload_callback()
                except ConfigError as error:
                    print(f"\nError: {error}", file=sys.stderr)
                else:
                    print("\nConfiguration reloaded successfully (SIGHUP).")
                print(TaskmasterShell.prompt, end="", flush=True)
            with lock:
                supervisor.update()
            stop_event.wait(interval)
    except Exception as error:
        logger.critical("Fatal monitor error", exc_info=True)
        if signal_state is None:
            raise
        signal_state.monitor_error = error
        stop_event.set()
        os.kill(os.getpid(), signal.SIGTERM)


def reload_config(supervisor: Supervisor, lock: LockType, config_path: str,
                reload_lock: LockType) -> None:
    with reload_lock:
        logger.info("Reloading configuration from %s", config_path)
        try:
            new_config = load_config(config_path)
        except ConfigError as error:
            logger.error("Configuration reload failed (%s): %s", config_path, error)
            raise
        with lock:
            supervisor.apply_config(new_config)
        logger.info("Configuration reloaded successfully (%s)", config_path)

def main() -> int:
    parser = argparse.ArgumentParser(prog="Taskmaster", description="Taskmaster: Process supervisor")
    parser.add_argument("config", help="Path to the configuration file")
    args = parser.parse_args()
    config_path = abspath(args.config)

    previous_level = logging.getLogger().level
    try:
        handler = configure_logging()
    except OSError as error:
        print(f"Error initializing logging: {error}", file=sys.stderr)
        return 1
    try:
        logger.info("Taskmaster starting")
        try:
            logger.info("Loading configuration from %s", config_path)
            config = load_config(config_path)
        except ConfigError as error:
            print(error, file=sys.stderr)
            logger.error("Configuration loading failed (%s): %s", config_path, error)
            return 1
        logger.info("Configuration loaded successfully (%s)", config_path)

        supervisor = Supervisor(config)
        lock = Lock()
        reload_lock = Lock()
        reload_callback = partial(reload_config, supervisor, lock, config_path, reload_lock)
        stop_event = Event()
        signal_state = SignalState()
        taskmaster_shell = TaskmasterShell(supervisor, lock, reload_callback, signal_state)
        monitor_thread = Thread(
            target=monitor_loop,
            args=(supervisor, lock, stop_event),
            kwargs={
                "signal_state": signal_state,
                "reload_callback": reload_callback
            },
            name="taskmaster-monitor"
        )
        previous_sighup_handler = signal.signal(signal.SIGHUP, partial(handle_sighup, signal_state))

        try:
            previous_sigterm_handler = signal.signal(signal.SIGTERM, partial(handle_sigterm, signal_state))
            try:
                try:
                    if not signal_state.shutdown_requested:
                        supervisor.start_all()
                    if not signal_state.shutdown_requested:
                        monitor_thread.start()
                    try:
                        signal_state.shell_active = True
                        if not signal_state.shutdown_requested:
                            taskmaster_shell.cmdloop()
                    finally:
                        signal_state.shell_active = False
                except KeyboardInterrupt:
                    logger.info("Shutdown requested via SIGINT (Ctrl+C)")
                except ShutdownRequested:
                    pass
                finally:
                    if signal_state.monitor_error is not None:
                        logger.info("Shutdown requested due to monitor failure")
                    elif signal_state.shutdown_requested:
                        logger.info("Shutdown requested via SIGTERM")
                    print("\nStopping Taskmaster...")
                    stop_event.set()
                    if monitor_thread.is_alive():
                        monitor_thread.join()
                    supervisor.shutdown()
            finally:
                signal.signal(signal.SIGTERM, previous_sigterm_handler)
        finally:
            signal.signal(signal.SIGHUP, previous_sighup_handler)
        if signal_state.monitor_error is not None:
            print(f"Fatal monitor error: {signal_state.monitor_error}", file=sys.stderr)
            return 1
    except Exception:
        logger.exception("Unexpected Taskmaster error")
        raise
    finally:
        try:
            logger.info("Taskmaster shutting down")
        finally:
            close_logging(handler, previous_level)
    return 0


if __name__ == "__main__":
    sys.exit(main())