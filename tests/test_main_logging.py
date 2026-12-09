
import io
import logging
import os
import signal
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from threading import Event, Lock
from unittest.mock import Mock, patch

from src.config import ConfigError
from src.main import main, monitor_loop, reload_config
from src.signal import ShutdownRequested, SignalState


class TestMainLogging(unittest.TestCase):

    def setUp(self):
        self.supervisor = Mock()
        self.lock = Lock()
        self.reload_lock = Lock()
        self.stop_event = Event()
        self.signal_state = SignalState()

        self.config_path = "/tmp/config.yaml"
        self.config = Mock()

        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

        self.stack.enter_context(redirect_stdout(self.stdout))
        self.stack.enter_context(redirect_stderr(self.stderr))

    def assert_log(self, logs, level, message):
        matching = [
            record
            for record in logs.records
            if record.name == "src.main"
            and record.levelno == level
            and record.getMessage() == message
        ]

        self.assertEqual(
            len(matching),
            1,
            f"Expected exactly one log: {message}\n"
            f"Actual logs: {logs.output}",
        )

        return matching[0]

    def prepare_main(self):
        self.stack.enter_context(
            patch("sys.argv", ["taskmaster", self.config_path])
        )

        self.mock_configure_logging = self.stack.enter_context(
            patch("src.main.configure_logging")
        )

        self.mock_close_logging = self.stack.enter_context(
            patch("src.main.close_logging")
        )

        self.mock_load_config = self.stack.enter_context(
            patch(
                "src.main.load_config",
                return_value=self.config,
            )
        )

        self.stack.enter_context(
            patch(
                "src.main.Supervisor",
                return_value=self.supervisor,
            )
        )

        self.stack.enter_context(
            patch(
                "src.main.SignalState",
                return_value=self.signal_state,
            )
        )

        self.mock_shell = self.stack.enter_context(
            patch("src.main.TaskmasterShell")
        ).return_value

        self.mock_thread = self.stack.enter_context(
            patch("src.main.Thread")
        ).return_value

        self.mock_thread.is_alive.return_value = False

        self.stack.enter_context(
            patch("src.main.signal.signal")
        )

    def test_reload_success_logged(self):
        with patch(
            "src.main.load_config",
            return_value=self.config,
        ):
            with self.assertLogs("src.main", level="INFO") as logs:
                reload_config(
                    self.supervisor,
                    self.lock,
                    self.config_path,
                    self.reload_lock,
                )

        self.supervisor.apply_config.assert_called_once_with(
            self.config
        )

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.INFO,
            f"Reloading configuration from {self.config_path}",
        )

        self.assert_log(
            logs,
            logging.INFO,
            f"Configuration reloaded successfully ({self.config_path})",
        )

    def test_reload_failure_logged_and_propagated(self):
        error = ConfigError("Invalid configuration")

        with patch(
            "src.main.load_config",
            side_effect=error,
        ):
            with self.assertLogs("src.main", level="INFO") as logs:
                with self.assertRaises(ConfigError) as caught:
                    reload_config(
                        self.supervisor,
                        self.lock,
                        self.config_path,
                        self.reload_lock,
                    )

        self.assertIs(caught.exception, error)
        self.supervisor.apply_config.assert_not_called()

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.ERROR,
            f"Configuration reload failed ({self.config_path}): "
            "Invalid configuration",
        )

        self.assertFalse(self.lock.locked())
        self.assertFalse(self.reload_lock.locked())

    def test_reload_apply_failure_does_not_log_success(self):
        self.supervisor.apply_config.side_effect = RuntimeError(
            "Apply failed"
        )

        with patch(
            "src.main.load_config",
            return_value=self.config,
        ):
            with self.assertLogs("src.main", level="INFO") as logs:
                with self.assertRaises(RuntimeError):
                    reload_config(
                        self.supervisor,
                        self.lock,
                        self.config_path,
                        self.reload_lock,
                    )

        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            f"Reloading configuration from {self.config_path}",
        )

        self.assertFalse(self.lock.locked())
        self.assertFalse(self.reload_lock.locked())

    def test_sighup_reload_request_logged(self):
        self.signal_state.reload_requested = True

        self.supervisor.update.side_effect = self.stop_event.set
        reload_callback = Mock()

        with self.assertLogs("src.main", level="INFO") as logs:
            monitor_loop(
                self.supervisor,
                self.lock,
                self.stop_event,
                signal_state=self.signal_state,
                reload_callback=reload_callback,
            )

        reload_callback.assert_called_once_with()

        self.assertFalse(self.signal_state.reload_requested)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "Configuration reload requested via SIGHUP",
        )

    def test_monitor_failure_logged_as_critical(self):
        error = RuntimeError("Monitor crashed")
        self.supervisor.update.side_effect = error

        with patch("src.main.os.kill") as mock_kill:
            with self.assertLogs("src.main", level="INFO") as logs:
                monitor_loop(
                    self.supervisor,
                    self.lock,
                    self.stop_event,
                    signal_state=self.signal_state,
                )

        record = self.assert_log(
            logs,
            logging.CRITICAL,
            "Fatal monitor error",
        )

        self.assertIsNotNone(record.exc_info)
        self.assertIs(record.exc_info[1], error)

        self.assertIs(self.signal_state.monitor_error, error)
        self.assertTrue(self.stop_event.is_set())

        mock_kill.assert_called_once_with(
            os.getpid(),
            signal.SIGTERM,
        )

        self.assertFalse(self.lock.locked())

    def test_monitor_failure_without_signal_state_propagates(self):
        error = RuntimeError("Monitor crashed")
        self.supervisor.update.side_effect = error

        with patch("src.main.os.kill") as mock_kill:
            with self.assertLogs("src.main", level="INFO") as logs:
                with self.assertRaises(RuntimeError) as caught:
                    monitor_loop(
                        self.supervisor,
                        self.lock,
                        self.stop_event,
                    )

        self.assertIs(caught.exception, error)

        record = self.assert_log(
            logs,
            logging.CRITICAL,
            "Fatal monitor error",
        )

        self.assertIsNotNone(record.exc_info)
        self.assertIs(record.exc_info[1], error)

        mock_kill.assert_not_called()

    def test_main_logs_successful_configuration_loading(self):
        self.prepare_main()

        with self.assertLogs("src.main", level="INFO") as logs:
            result = main()

        self.assertEqual(result, 0)

        self.assert_log(
            logs,
            logging.INFO,
            "Taskmaster starting",
        )

        self.assert_log(
            logs,
            logging.INFO,
            f"Loading configuration from {self.config_path}",
        )

        self.assert_log(
            logs,
            logging.INFO,
            f"Configuration loaded successfully ({self.config_path})",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "Taskmaster shutting down",
        )

        self.mock_close_logging.assert_called_once()

    def test_main_logs_invalid_configuration(self):
        self.prepare_main()

        self.mock_load_config.side_effect = ConfigError(
            "Invalid configuration"
        )

        with self.assertLogs("src.main", level="INFO") as logs:
            result = main()

        self.assertEqual(result, 1)

        self.assert_log(
            logs,
            logging.ERROR,
            f"Configuration loading failed ({self.config_path}): "
            "Invalid configuration",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "Taskmaster shutting down",
        )

        self.assertFalse(
            any(
                "Configuration loaded successfully"
                in record.getMessage()
                for record in logs.records
            )
        )

        self.supervisor.start_all.assert_not_called()
        self.mock_thread.start.assert_not_called()
        self.mock_close_logging.assert_called_once()

    def test_main_logs_keyboard_interrupt(self):
        self.prepare_main()

        self.mock_shell.cmdloop.side_effect = KeyboardInterrupt

        with self.assertLogs("src.main", level="INFO") as logs:
            result = main()

        self.assertEqual(result, 0)

        self.assert_log(
            logs,
            logging.INFO,
            "Shutdown requested via SIGINT (Ctrl+C)",
        )

        self.supervisor.shutdown.assert_called_once()
        self.mock_close_logging.assert_called_once()

    def test_main_logs_sigterm_shutdown(self):
        self.prepare_main()

        def request_shutdown():
            self.signal_state.shutdown_requested = True
            raise ShutdownRequested()

        self.mock_shell.cmdloop.side_effect = request_shutdown

        with self.assertLogs("src.main", level="INFO") as logs:
            result = main()

        self.assertEqual(result, 0)

        self.assert_log(
            logs,
            logging.INFO,
            "Shutdown requested via SIGTERM",
        )

        self.supervisor.shutdown.assert_called_once()
        self.mock_close_logging.assert_called_once()

    def test_main_logs_monitor_failure_shutdown(self):
        self.prepare_main()

        def fail_monitor():
            self.signal_state.monitor_error = RuntimeError(
                "Monitor crashed"
            )

        self.mock_shell.cmdloop.side_effect = fail_monitor

        with self.assertLogs("src.main", level="INFO") as logs:
            result = main()

        self.assertEqual(result, 1)

        self.assert_log(
            logs,
            logging.INFO,
            "Shutdown requested due to monitor failure",
        )

        self.assertFalse(
            self.signal_state.shutdown_requested
        )

        self.supervisor.shutdown.assert_called_once()
        self.mock_close_logging.assert_called_once()

    def test_main_logs_unexpected_exception_and_propagates(self):
        self.prepare_main()

        error = RuntimeError("Unexpected internal error")

        self.mock_shell.cmdloop.side_effect = error

        with self.assertLogs("src.main", level="INFO") as logs:
            with self.assertRaises(RuntimeError) as caught:
                main()

        self.assertIs(caught.exception, error)

        record = self.assert_log(
            logs,
            logging.ERROR,
            "Unexpected Taskmaster error",
        )

        self.assertIsNotNone(record.exc_info)
        self.assertIs(record.exc_info[1], error)

        self.assert_log(
            logs,
            logging.INFO,
            "Taskmaster shutting down",
        )

        self.supervisor.shutdown.assert_called_once()
        self.mock_close_logging.assert_called_once()


if __name__ == "__main__":
    unittest.main()
