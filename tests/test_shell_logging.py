
import io
import logging
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock

from src.shell import TaskmasterShell
from src.supervisor import Supervisor


class TestShellLogging(unittest.TestCase):

    def setUp(self):
        self.supervisor = Mock(spec=Supervisor)
        self.supervisor.processes = {}

        self.supervisor.start.return_value = True
        self.supervisor.stop.return_value = True
        self.supervisor.restart.return_value = True

        self.reload_callback = Mock()

        self.shell = TaskmasterShell(
            self.supervisor,
            reload_callback=self.reload_callback,
        )

        self.output = io.StringIO()

        redirect = redirect_stdout(self.output)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def assert_log(self, logs, level, message, index=0):
        record = logs.records[index]

        self.assertEqual(record.levelno, level)
        self.assertEqual(record.name, "src.shell")
        self.assertEqual(record.getMessage(), message)

    def test_action_commands_logged(self):
        for action in ("start", "stop", "restart"):
            with self.subTest(action=action):
                handler = getattr(self.supervisor, action)

                with self.assertLogs("src.shell", level="DEBUG") as logs:
                    self.shell.onecmd(f"{action} worker:0")

                handler.assert_called_once_with("worker:0")

                self.assertEqual(len(logs.records), 1)

                self.assert_log(
                    logs,
                    logging.INFO,
                    f"Shell command: {action} worker:0",
                )

    def test_invalid_target_logged(self):
        self.supervisor.start.side_effect = ValueError(
            "Unknown target"
        )

        with self.assertLogs("src.shell", level="INFO") as logs:
            self.shell.onecmd("start unknown")

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.INFO,
            "Shell command: start unknown",
        )

        self.assert_log(
            logs,
            logging.WARNING,
            "Shell command failed: start unknown: Unknown target",
            index=1,
        )

    def test_rejected_action_logged(self):
        self.supervisor.start.return_value = False

        with self.assertLogs("src.shell", level="INFO") as logs:
            self.shell.onecmd("start worker:0")

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.INFO,
            "Shell command: start worker:0",
        )

        self.assert_log(
            logs,
            logging.WARNING,
            "Shell command not accepted: start worker:0",
            index=1,
        )

    def test_invalid_arguments_do_not_generate_logs(self):
        commands = (
            "start",
            "stop worker other",
            "restart",
            "reload unexpected",
            "exit unexpected",
        )

        with self.assertNoLogs("src.shell", level="DEBUG"):
            for command in commands:
                self.shell.onecmd(command)

        self.supervisor.start.assert_not_called()
        self.supervisor.stop.assert_not_called()
        self.supervisor.restart.assert_not_called()
        self.reload_callback.assert_not_called()

    def test_reload_request_logged(self):
        with self.assertLogs("src.shell", level="DEBUG") as logs:
            self.shell.onecmd("reload")

        self.reload_callback.assert_called_once_with()

        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "Configuration reload requested from shell",
        )

    def test_reload_unavailable_logged(self):
        self.shell.reload_callback = None

        with self.assertLogs("src.shell", level="INFO") as logs:
            self.shell.onecmd("reload")

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.INFO,
            "Configuration reload requested from shell",
        )

        self.assert_log(
            logs,
            logging.WARNING,
            "Configuration reload unavailable",
            index=1,
        )

    def test_exit_logged(self):
        with self.assertLogs("src.shell", level="DEBUG") as logs:
            result = self.shell.onecmd("exit")

        self.assertTrue(result)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "Taskmaster shutdown requested from shell",
        )

    def test_eof_logged(self):
        with self.assertLogs("src.shell", level="DEBUG") as logs:
            result = self.shell.onecmd("EOF")

        self.assertTrue(result)
        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.DEBUG,
            "EOF received in control shell",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "Taskmaster shutdown requested from shell",
            index=1,
        )

    def test_unknown_command_logged_at_debug_level(self):
        with self.assertLogs("src.shell", level="DEBUG") as logs:
            self.shell.onecmd("foobar")

        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.DEBUG,
            "Unknown shell command: foobar",
        )

    def test_read_only_commands_do_not_generate_logs(self):
        with self.assertNoLogs("src.shell", level="DEBUG"):
            self.shell.onecmd("status")
            self.shell.onecmd("help")
            self.shell.onecmd("")


if __name__ == "__main__":
    unittest.main()
