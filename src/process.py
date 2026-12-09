import logging
import os
import shlex
import signal
import subprocess
import time
from contextlib import ExitStack
from enum import Enum, auto
from typing import BinaryIO

from src.config import ProgramConfig

logger = logging.getLogger(__name__)

class ProcessState(Enum):
    STOPPED = auto()
    STARTING = auto()
    RUNNING = auto()
    STOPPING = auto()
    EXITED = auto()
    BACKOFF = auto()
    FATAL = auto()


class ManagedProcess:
    def __init__(self, name: str, config: ProgramConfig, index: int = 0) -> None:
        self.name = name
        self.config = config
        self.index = index

        self.process: subprocess.Popen | None = None
        self.state = ProcessState.STOPPED

        self.start_time: float | None = None
        self.stop_time: float | None = None
        self.exit_code: int | None = None
        self.error: str | None = None
        self.kill_sent: bool = False

    @property
    def identifier(self) -> str:
        return f"{self.name}_{self.index}"

    @property
    def pid(self) -> int | None:
        """Return the child PID, if it exists."""
        if self.process is not None and self.process.poll() is None:
            return self.process.pid
        return None

    def start(self) -> bool:
        """Launch the child process."""
        self.poll()

        if self.process is not None:
            return False

        self.start_time = None
        self.stop_time = None
        self.exit_code = None
        self.error = None
        self.kill_sent = False

        try:
            args = shlex.split(self.config.cmd)
            if not args:
                raise ValueError("Empty command")
            
            env = os.environ.copy()
            env.update(self.config.env)

            with ExitStack() as stack:
                stdout = self._open_output(self.config.stdout, stack)
                stderr = self._open_output(self.config.stderr, stack)

                self.process = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout,
                    stderr=stderr,
                    cwd=self.config.workingdir,
                    env=env,
                    umask=self.config.umask,
                    start_new_session=True,
                )

            self.start_time = time.monotonic()

            if self.config.starttime == 0:
                self.state = ProcessState.RUNNING
            else:
                self.state = ProcessState.STARTING
            logger.info("%s started (pid=%d, state=%s)", self.identifier, self.process.pid, self.state.name)    
            return True
        except (OSError, ValueError) as error:
            self.error = str(error)
            self.state = ProcessState.BACKOFF
            logger.error("%s failed to start: %s", self.identifier, self.error)
            return False


    def poll(self) -> int | None:
        """Refresh process status without blocking."""
        if self.process is None:
            return self.exit_code
        return_code = self.process.poll()
        if return_code is None:
            return None
        self.exit_code = return_code
        if self.state is ProcessState.STARTING:
            self.state = ProcessState.BACKOFF
            logger.warning("%s exited during startup (pid=%d, code=%d)",
                self.identifier, self.process.pid, return_code)
        elif self.state is ProcessState.RUNNING:
            self.state = ProcessState.EXITED
            logger.info("%s exited (pid=%d, code=%d)", self.identifier,
                self.process.pid, return_code)
        elif self.state is ProcessState.STOPPING:
            self.state = ProcessState.STOPPED
            logger.info("%s stopped (pid=%d, code=%d)", self.identifier,
                self.process.pid, return_code)
        self.process = None
        return return_code


    def stop(self) -> bool:
        """Request a graceful shutdown."""
        self.poll()

        if self.process is None:
            return False
        
        if self.state is ProcessState.STOPPING:
            return False
        
        try:
            sig = getattr(signal, self.config.stopsignal)
            os.killpg(self.process.pid, sig)
            self.state = ProcessState.STOPPING
            self.stop_time = time.monotonic()
            logger.info("%s stopping (pid=%d, signal=%s)", self.identifier,
                self.process.pid, self.config.stopsignal)
            return True
        except ProcessLookupError:
            self.poll()
            return False
        except OSError as error:
            self.error = str(error)
            logger.error("%s failed to stop (pid=%d): %s", self.identifier,
                self.process.pid, self.error)
            return False

    def update(self) -> None:
        """Update process state and stop timeout."""
        self.poll()

        if self.process is None:
            return

        now = time.monotonic()
        if self.state is ProcessState.STARTING:
            if self.start_time is not None:
                elapsed = now - self.start_time
                if elapsed >= self.config.starttime:
                    self.state = ProcessState.RUNNING
                    logger.info("%s successfully started (pid=%d, uptime=%.2fs)",
                        self.identifier, self.process.pid, elapsed)
        elif self.state is ProcessState.STOPPING:
            if self.stop_time is not None and not self.kill_sent:
                elapsed = now - self.stop_time
                if elapsed >= self.config.stoptime:
                    try:
                        os.killpg(self.process.pid, signal.SIGKILL)
                        self.kill_sent = True
                        logger.warning("%s stop timeout exceeded (pid=%d, elapsed=%.2fs), SIGKILL sent",
                            self.identifier, self.process.pid, elapsed)
                    except ProcessLookupError:
                        self.poll()
                        return
                    except OSError as error:
                        error_string = str(error)
                        if error_string != self.error:
                            logger.error("%s failed to send SIGKILL (pid=%d): %s",
                                self.identifier, self.process.pid, error_string)
                        self.error = error_string
                        return

    def cleanup(self) -> None:
        """Release resources after process termination."""
        self.poll()

        if self.process is None:
            return
        
        self.state = ProcessState.STOPPING
        if self.stop_time is None:
            self.stop_time = time.monotonic()

        try:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.kill_sent = True
            logger.info("%s cleanup: SIGKILL sent (pid=%d)", self.identifier, self.process.pid)
        except ProcessLookupError:
            pass
        except OSError as error:
            self.error = str(error)
            logger.error("%s cleanup failed to send SIGKILL (pid=%d): %s",
                self.identifier, self.process.pid, self.error)
            return
        
        try:
            self.process.wait(timeout=3)
            self.poll()
        except ProcessLookupError:
            self.poll()
            return
        except (OSError, subprocess.TimeoutExpired) as error:
            self.error = str(error)
            logger.error("%s cleanup failed while waiting for termination (pid=%d): %s",
                self.identifier, self.process.pid, self.error)
            return
        

    def _open_output(self, path: str | None, stack: ExitStack) -> int | BinaryIO:
        if path is None:
            return subprocess.DEVNULL
        return stack.enter_context(open(path, "ab"))

        