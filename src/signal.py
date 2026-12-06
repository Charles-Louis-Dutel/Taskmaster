from dataclasses import dataclass
from types import FrameType


@dataclass
class SignalState:
    reload_requested: bool = False
    shutdown_requested: bool = False
    shell_active: bool = False
    command_running: bool = False
    monitor_error: Exception | None = None


class ShutdownRequested(Exception):
    """Raised to interrupt the shell during shutdown."""


def handle_sighup(state: SignalState, signum: int, frame: FrameType | None) -> None:
    state.reload_requested = True


def handle_sigterm(state: SignalState, signum: int, frame: FrameType | None) -> None:
    state.shutdown_requested = True
    if state.shell_active and not state.command_running:
        raise ShutdownRequested()