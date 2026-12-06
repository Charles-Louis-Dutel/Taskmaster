
import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock

from src.config import ConfigError
from src.process import ProcessState
from src.shell import TaskmasterShell


class TestTaskmasterShell(unittest.TestCase):

    def setUp(self):
        self.nginx = SimpleNamespace(
            name="nginx",
            index=0,
            state=ProcessState.RUNNING,
            pid=1234,
        )
        self.worker = SimpleNamespace(
            name="worker",
            index=0,
            state=ProcessState.STOPPED,
            pid=None,
        )

        self.supervisor = Mock()
        self.supervisor.processes = {
            "nginx": [self.nginx],
            "worker": [self.worker],
        }

        def resolve(target):
            if target == "nginx" or target == "nginx:0":
                return [self.nginx]
            if target == "worker" or target == "worker:0":
                return [self.worker]
            raise ValueError(f"Unknown target: {target}")

        self.supervisor._resolve.side_effect = resolve
        self.shell = TaskmasterShell(self.supervisor)

    def execute(self, command):
        output = io.StringIO()

        with redirect_stdout(output):
            result = self.shell.onecmd(command)

        return output.getvalue(), result

    def test_status_all(self):
        output, _ = self.execute("status")

        self.assertIn("nginx:0", output)
        self.assertIn("worker:0", output)
        self.assertIn("RUNNING", output)
        self.assertIn("STOPPED", output)
        self.assertIn("1234", output)

    def test_status_target(self):
        output, _ = self.execute("status nginx")

        self.assertIn("nginx:0", output)
        self.assertNotIn("worker:0", output)

    def test_status_instance(self):
        output, _ = self.execute("status nginx:0")

        self.assertIn("nginx:0", output)

    def test_status_invalid_target(self):
        output, _ = self.execute("status invalid")

        self.assertIn("Error", output)

    def test_exit(self):
        _, result = self.execute("exit")
        self.assertTrue(result)

    def test_eof(self):
        _, result = self.execute("EOF")
        self.assertIs(result, True)

    def test_emptyline_does_not_repeat_command(self):
        self.execute("status")
        self.supervisor._resolve.reset_mock()

        output, _ = self.execute("")

        self.assertEqual(output, "")
        self.supervisor._resolve.assert_not_called()


    def test_start_program(self):
        self.supervisor.start.return_value = True

        output, result = self.execute("start nginx")

        self.supervisor.start.assert_called_once_with("nginx")
        self.assertIn("Start requested for nginx", output)
        self.assertFalse(result)

    def test_stop_program(self):
        self.supervisor.stop.return_value = True

        output, result = self.execute("stop nginx")

        self.supervisor.stop.assert_called_once_with("nginx")
        self.assertIn("Stop requested for nginx", output)
        self.assertFalse(result)

    def test_restart_program(self):
        self.supervisor.restart.return_value = True

        output, result = self.execute("restart worker")

        self.supervisor.restart.assert_called_once_with("worker")
        self.assertIn("Restart requested for worker", output)
        self.assertFalse(result)

    def test_actions_on_specific_instance(self):
        for action in ("start", "stop", "restart"):
            with self.subTest(action=action):
                handler = getattr(self.supervisor, action)
                handler.return_value = True

                output, result = self.execute(
                    f"{action} nginx:0"
                )

                handler.assert_called_once_with("nginx:0")
                self.assertIn("nginx:0", output)
                self.assertFalse(result)

    def test_actions_rejected(self):
        for action in ("start", "stop", "restart"):
            with self.subTest(action=action):
                handler = getattr(self.supervisor, action)
                handler.return_value = False

                output, result = self.execute(f"{action} nginx")

                handler.assert_called_once_with("nginx")
                self.assertIn(
                    f"No {action} request accepted for nginx",
                    output,
                )
                self.assertFalse(result)

    def test_actions_missing_argument(self):
        for action in ("start", "stop", "restart"):
            with self.subTest(action=action):
                output, result = self.execute(action)

                handler = getattr(self.supervisor, action)
                handler.assert_not_called()
                self.assertIn(
                    f"Usage: {action} <target>",
                    output,
                )
                self.assertFalse(result)

    def test_actions_too_many_arguments(self):
        for action in ("start", "stop", "restart"):
            with self.subTest(action=action):
                output, result = self.execute(
                    f"{action} nginx worker"
                )

                handler = getattr(self.supervisor, action)
                handler.assert_not_called()
                self.assertIn(
                    f"Usage: {action} <target>",
                    output,
                )
                self.assertFalse(result)

    def test_actions_invalid_target(self):
        for action in ("start", "stop", "restart"):
            with self.subTest(action=action):
                handler = getattr(self.supervisor, action)
                handler.side_effect = ValueError("Unknown target")

                output, result = self.execute(
                    f"{action} invalid"
                )

                handler.assert_called_once_with("invalid")
                self.assertIn("Error: Unknown target", output)
                self.assertFalse(result)

    def test_action_extra_whitespace(self):
        self.supervisor.start.return_value = True

        self.execute("start    nginx   ")

        self.supervisor.start.assert_called_once_with("nginx")

    def test_unknown_command(self):
        output, result = self.execute("hello")

        self.assertIn("Error: Unknown command: hello", output)
        self.assertFalse(result)

    def test_status_too_many_arguments(self):
        output, result = self.execute("status nginx worker")

        self.supervisor._resolve.assert_not_called()
        self.assertIn("Usage: status [target]", output)
        self.assertFalse(result)

    def test_exit_with_argument(self):
        output, result = self.execute("exit nginx")

        self.assertIn("Usage: exit", output)
        self.assertIs(result, False)


    def test_actions_hold_lock(self):
        lock_states = []

        def handler(target):
            lock_states.append(self.shell.lock.locked())
            return True

        for action in ("start", "stop", "restart"):
            getattr(self.supervisor, action).side_effect = handler
            self.execute(f"{action} nginx")

        self.assertEqual(lock_states, [True, True, True])
        self.assertFalse(self.shell.lock.locked())

    def test_status_holds_lock(self):
        original_resolve = self.supervisor._resolve.side_effect
        lock_states = []

        def resolve(target):
            lock_states.append(self.shell.lock.locked())
            return original_resolve(target)

        self.supervisor._resolve.side_effect = resolve

        self.execute("status nginx")

        self.assertEqual(lock_states, [True])
        self.assertFalse(self.shell.lock.locked())


class TestShellReload(unittest.TestCase):
    def setUp(self) -> None:
        self.supervisor = Mock()
        self.callback = Mock()

        self.shell = TaskmasterShell(
            self.supervisor,
            reload_callback=self.callback,
        )

    def execute_reload(self, arg=""):
        output = io.StringIO()

        with redirect_stdout(output):
            self.shell.do_reload(arg)

        return output.getvalue()

    def test_reload_calls_callback(self):
        output = self.execute_reload()

        self.callback.assert_called_once_with()
        self.assertIn(
            "Configuration reloaded successfully.",
            output,
        )

    def test_reload_accepts_whitespace(self):
        self.execute_reload("   ")

        self.callback.assert_called_once_with()

    def test_reload_rejects_arguments(self):
        output = self.execute_reload("worker")

        self.callback.assert_not_called()
        self.assertIn("Usage: reload", output)

    def test_reload_without_callback(self):
        self.shell.reload_callback = None

        output = self.execute_reload()

        self.assertIn("Error: Reload unavailable", output)

    def test_reload_handles_config_error(self):
        self.callback.side_effect = ConfigError(
            "Invalid configuration"
        )

        output = self.execute_reload()

        self.callback.assert_called_once_with()
        self.assertIn("Error: Invalid configuration", output)
        self.assertNotIn("successfully", output)

    def test_reload_propagates_unexpected_error(self):
        self.callback.side_effect = RuntimeError(
            "Unexpected failure"
        )

        with redirect_stdout(io.StringIO()):
            with self.assertRaises(RuntimeError):
                self.shell.do_reload("")

    def test_reload_does_not_acquire_shell_lock(self):
        def callback():
            self.assertFalse(self.shell.lock.locked())

        self.callback.side_effect = callback

        self.execute_reload()

        self.callback.assert_called_once_with()

if __name__ == "__main__":
    unittest.main()
