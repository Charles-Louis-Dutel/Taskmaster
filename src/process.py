import os
import shlex
import signal
import subprocess
import time
from contextlib import ExitStack
from enum import Enum, auto
from typing import BinaryIO

from config import ProgramConfig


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

    @property
    def pid(self) -> int | None:
        """Return the child PID, if it exists."""
        if self.process is not None and self.process.poll() is None:
            return self.process.pid
        return None

    def start(self) -> bool:
        """Launch the child process."""
        self.poll()

        if self.pid is not None:
            return False

        self.start_time = None
        self.stop_time = None
        self.exit_code = None
        self.error = None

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
                
                return True
        except (OSError, ValueError) as error:
            self.error = str(error)
            self.state = ProcessState.BACKOFF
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
        elif self.state is ProcessState.RUNNING:
            self.state = ProcessState.EXITED
        elif self.state is ProcessState.STOPPING:
            self.state = ProcessState.STOPPED
        self.process = None
        return return_code


    def stop(self) -> bool:
        """Request a graceful shutdown."""
        raise NotImplementedError

    def update(self) -> None:
        """Update process state and stop timeout."""
        raise NotImplementedError

    def cleanup(self) -> None:
        """Release resources after process termination."""
        raise NotImplementedError

    def _open_output(self, path: str | None, stack: ExitStack) -> int | BinaryIO:
        if path is None:
            return subprocess.DEVNULL
        return stack.enter_context(open(path, "ab"))

        