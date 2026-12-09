import cmd
import logging
from _thread import LockType
from collections.abc import Callable
from threading import Lock

from src.config import ConfigError
from src.process import ManagedProcess
from src.signal import SignalState
from src.supervisor import Supervisor

logger = logging.getLogger(__name__)

class TaskmasterShell(cmd.Cmd):
    intro = "Taskmaster control shell. Type help for commands."
    prompt = "taskmaster> "

    def __init__(self, supervisor: Supervisor, lock: LockType | None = None,
            reload_callback: Callable[[], None] | None = None,
            signal_state: SignalState | None = None) -> None:
        super().__init__()
        self.supervisor = supervisor
        self.lock = lock if lock is not None else Lock()
        self.reload_callback = reload_callback
        self.signal_state = signal_state


    def onecmd(self, line: str) -> bool:
        if self.signal_state is None:
            return super().onecmd(line)

        self.signal_state.command_running = True

        try:
            if self.signal_state.shutdown_requested:
                return True
            return super().onecmd(line)
        finally:
            self.signal_state.command_running = False


    def postcmd(self, stop: bool, line: str) -> bool:
        if (self.signal_state is not None and self.signal_state.shutdown_requested):
            return True
        return stop    


    def do_status(self, arg: str) -> None:
        """Show the status of all programs or a specific target."""
        args = arg.split()
        if len(args) > 1:
            print("Usage: status [target]")
            return
        rows: list[tuple[str, str, int | None]] = []
        try:
            with self.lock:
                processes_list: list[ManagedProcess] = []
                if args:
                        processes_list = self.supervisor._resolve(args[0])
                else:
                    for processes in self.supervisor.processes.values():
                        for process in processes:
                            processes_list.append(process)

                for process in processes_list:
                    rows.append((f"{process.name}:{process.index}", process.state.name, process.pid))
        except ValueError as error:
            print(f"Error: {error}")
            return
        
        print(f"{'PROGRAM':<20} {'STATE':<12} {'PID':<8}")
        for instance_name, state, pid in rows:
            display_pid = pid if pid is not None else "-"
            print(f"{instance_name:<20} {state:<12} {display_pid:<8}")


    def do_exit(self, arg: str) -> bool:
        """Exit the supervisor shell"""
        if arg.strip():
            print("Usage: exit")
            return False
        logger.info("Taskmaster shutdown requested from shell")
        return True


    def do_EOF(self, arg: str) -> bool:
        """Exit the supervisor shell"""
        logger.debug("EOF received in control shell")
        return self.do_exit(arg)


    def emptyline(self) -> None:
        return


    def _execute_action(self, action: str, arg: str, handler: Callable[[str], bool]) -> None:
        args = arg.split()
        if len(args) != 1:
            print(f"Usage: {action} <target>")
            return
        logger.info("Shell command: %s %s", action, args[0])
        result: bool
        try:
            with self.lock:
                result = handler(args[0])
        except ValueError as error:
            print(f"Error: {error}")
            logger.warning("Shell command failed: %s %s: %s", action, args[0],
                error)
            return
        if result is False:
            print(f"No {action} request accepted for {args[0]}")
            logger.warning("Shell command not accepted: %s %s", action, args[0])
            return
        print(f"{action.capitalize()} requested for {args[0]}")


    def do_start(self, arg: str) -> None:
        """Start a program or a specific instance."""
        self._execute_action("start", arg, self.supervisor.start)


    def do_stop(self, arg: str) -> None:
        """Stop a program or a specific instance."""
        self._execute_action("stop", arg, self.supervisor.stop)


    def do_restart(self, arg: str) -> None:
        """Restart a program or a specific instance."""
        self._execute_action("restart", arg, self.supervisor.restart)


    def default(self, line: str) -> None:
        print(f"Error: Unknown command: {line}")
        logger.debug("Unknown shell command: %s", line)


    def do_reload(self, arg: str) -> None:
        """Reload the Taskmaster configuration"""
        if arg.strip():
            print("Usage: reload")
            return
        logger.info("Configuration reload requested from shell")
        if self.reload_callback is None:
            print("Error: Reload unavailable")
            logger.warning("Configuration reload unavailable")
            return
        try:
            self.reload_callback()
        except ConfigError as error:
            print(f"Error: {error}")
            return
        print("Configuration reloaded successfully.")
       
