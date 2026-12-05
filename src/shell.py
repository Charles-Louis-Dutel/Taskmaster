import cmd

from collections.abc import Callable

from src.supervisor import Supervisor
from src.process import ManagedProcess


class TaskmasterShell(cmd.Cmd):
    intro = "Taskmaster control shell. Type help for commands."
    prompt = "taskmaster> "

    def __init__(self, supervisor: Supervisor) -> None:
        super().__init__()
        self.supervisor = supervisor


    def do_status(self, arg: str) -> None:
        """Show the status of all programs or a specific target."""
        args = arg.split()
        if len(args) > 1:
            print("Usage: status [target]")
            return
        processes_list: list[ManagedProcess] = []
        if arg:
            try:
                processes_list = self.supervisor._resolve(args[0])
            except ValueError as error:
                print(f"Error: {error}")
                return
        else:
            for processes in self.supervisor.processes.values():
                for process in processes:
                    processes_list.append(process)

        print(f"{'PROGRAM':<20} {'STATE':<12} {'PID':<8}")
        for process in processes_list:
            instance_name = f"{process.name}:{process.index}"
            pid = process.pid
            if pid is None:
                pid = "-"
            print(f"{instance_name:<20} {process.state.name:<12} {pid:<8}")


    def do_exit(self, arg: str) -> bool:
        """Exit the supervisor shell"""
        if arg.strip():
            print("Usage: exit")
            return False
        return True


    def do_EOF(self, arg: str) -> bool:
        """Exit the supervisor shell"""
        return self.do_exit(arg)


    def emptyline(self) -> None:
        return


    def _execute_action(self, action: str, arg: str, handler: Callable[[str], bool]) -> None:
        args = arg.split()
        if len(args) != 1:
            print(f"Usage: {action} <target>")
            return
        try:
            result = handler(args[0])
            if result is False:
                print(f"No {action} request accepted for {args[0]}")
                return
            print(f"{action.capitalize()} requested for {args[0]}")
        except ValueError as error:
            print(f"Error: {error}")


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