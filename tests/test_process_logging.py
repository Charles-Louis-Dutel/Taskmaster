
import logging
import signal
import subprocess
import unittest
from unittest.mock import Mock, patch

from src.config import ProgramConfig
from src.process import ManagedProcess, ProcessState


class TestProcessLogging(unittest.TestCase):

    def setUp(self):
        self.config = Mock(spec=ProgramConfig)

        self.config.cmd = "sleep 60"
        self.config.env = {}
        self.config.stdout = None
        self.config.stderr = None
        self.config.workingdir = "/tmp"
        self.config.umask = 0o022
        self.config.starttime = 5
        self.config.stoptime = 10
        self.config.stopsignal = "SIGTERM"

        self.process = ManagedProcess(
            "worker",
            self.config,
            index=0,
        )

        self.child = Mock(spec=subprocess.Popen)
        self.child.pid = 1234
        self.child.poll.return_value = None

    def attach_child(self, state):
        self.process.process = self.child
        self.process.state = state

    def assert_log(self, logs, level, message, index=0):
        record = logs.records[index]

        self.assertEqual(record.levelno, level)
        self.assertEqual(record.name, "src.process")
        self.assertIn(message, record.getMessage())

    def test_start_logs_success(self):
        with patch(
            "src.process.subprocess.Popen",
            return_value=self.child,
        ):
            with self.assertLogs("src.process", level="INFO") as logs:
                result = self.process.start()

        self.assertTrue(result)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 started (pid=1234, state=STARTING)",
        )

    def test_start_logs_failure(self):
        with patch(
            "src.process.subprocess.Popen",
            side_effect=FileNotFoundError("Executable not found"),
        ):
            with self.assertLogs("src.process", level="ERROR") as logs:
                result = self.process.start()

        self.assertFalse(result)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.ERROR,
            "worker_0 failed to start: Executable not found",
        )

    def test_poll_logs_startup_exit(self):
        self.attach_child(ProcessState.STARTING)
        self.child.poll.return_value = 1

        with self.assertLogs("src.process", level="WARNING") as logs:
            result = self.process.poll()

        self.assertEqual(result, 1)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.WARNING,
            "worker_0 exited during startup (pid=1234, code=1)",
        )

    def test_poll_logs_running_exit(self):
        self.attach_child(ProcessState.RUNNING)
        self.child.poll.return_value = 0

        with self.assertLogs("src.process", level="INFO") as logs:
            result = self.process.poll()

        self.assertEqual(result, 0)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 exited (pid=1234, code=0)",
        )

    def test_poll_logs_stopped_process(self):
        self.attach_child(ProcessState.STOPPING)
        self.child.poll.return_value = -15

        with self.assertLogs("src.process", level="INFO") as logs:
            result = self.process.poll()

        self.assertEqual(result, -15)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 stopped (pid=1234, code=-15)",
        )

    def test_update_logs_successful_start_once(self):
        self.attach_child(ProcessState.STARTING)
        self.process.start_time = 100.0

        with patch(
            "src.process.time.monotonic",
            return_value=105.5,
        ):
            with self.assertLogs("src.process", level="INFO") as logs:
                self.process.update()

            with self.assertNoLogs("src.process", level="DEBUG"):
                self.process.update()

        self.assertEqual(self.process.state, ProcessState.RUNNING)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 successfully started "
            "(pid=1234, uptime=5.50s)",
        )

    def test_running_process_does_not_generate_logs(self):
        self.attach_child(ProcessState.RUNNING)

        with self.assertNoLogs("src.process", level="DEBUG"):
            for _ in range(10):
                self.process.update()

    def test_poll_does_not_log_exit_twice(self):
        self.attach_child(ProcessState.RUNNING)
        self.child.poll.return_value = 1

        with self.assertLogs("src.process", level="INFO") as logs:
            self.process.poll()

        self.assertEqual(len(logs.records), 1)

        with self.assertNoLogs("src.process", level="DEBUG"):
            for _ in range(10):
                self.process.poll()

    def test_stop_logs_signal(self):
        self.attach_child(ProcessState.RUNNING)

        with patch("src.process.os.killpg") as mock_killpg:
            with self.assertLogs("src.process", level="INFO") as logs:
                result = self.process.stop()

        self.assertTrue(result)

        mock_killpg.assert_called_once_with(
            1234,
            signal.SIGTERM,
        )

        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 stopping (pid=1234, signal=SIGTERM)",
        )

    def test_stop_logs_signal_failure(self):
        self.attach_child(ProcessState.RUNNING)

        with patch(
            "src.process.os.killpg",
            side_effect=PermissionError("Access denied"),
        ):
            with self.assertLogs("src.process", level="ERROR") as logs:
                result = self.process.stop()

        self.assertFalse(result)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.ERROR,
            "worker_0 failed to stop (pid=1234): Access denied",
        )

    def test_update_logs_stop_timeout(self):
        self.attach_child(ProcessState.STOPPING)
        self.process.stop_time = 100.0

        with (
            patch("src.process.time.monotonic", return_value=110.5),
            patch("src.process.os.killpg") as mock_killpg,
        ):
            with self.assertLogs("src.process", level="WARNING") as logs:
                self.process.update()

        mock_killpg.assert_called_once_with(
            1234,
            signal.SIGKILL,
        )

        self.assertTrue(self.process.kill_sent)
        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.WARNING,
            "worker_0 stop timeout exceeded "
            "(pid=1234, elapsed=10.50s), SIGKILL sent",
        )

    def test_update_does_not_log_sigkill_twice(self):
        self.attach_child(ProcessState.STOPPING)
        self.process.stop_time = 100.0
        self.process.kill_sent = True

        with (
            patch("src.process.time.monotonic", return_value=120.0),
            patch("src.process.os.killpg") as mock_killpg,
        ):
            with self.assertNoLogs("src.process", level="DEBUG"):
                for _ in range(10):
                    self.process.update()

        mock_killpg.assert_not_called()

    def test_update_deduplicates_sigkill_errors(self):
        self.attach_child(ProcessState.STOPPING)
        self.process.stop_time = 100.0

        def fail_killpg(*args):
            raise PermissionError(1, "Operation not permitted")

        with (
            patch("src.process.time.monotonic", return_value=120.0),
            patch(
                "src.process.os.killpg",
                side_effect=fail_killpg,
            ) as mock_killpg,
        ):
            with self.assertLogs("src.process", level="ERROR") as logs:
                for _ in range(5):
                    self.process.update()

            self.assertEqual(len(logs.records), 1)
            self.assertEqual(mock_killpg.call_count, 5)

            self.assert_log(
                logs,
                logging.ERROR,
                "worker_0 failed to send SIGKILL (pid=1234)",
            )

            mock_killpg.side_effect = OSError("Different error")

            with self.assertLogs("src.process", level="ERROR") as logs:
                self.process.update()

            self.assertEqual(len(logs.records), 1)

            self.assert_log(
                logs,
                logging.ERROR,
                "Different error",
            )

        self.assertFalse(self.process.kill_sent)

    def test_cleanup_logs_sigkill(self):
        self.attach_child(ProcessState.RUNNING)

        self.child.poll.side_effect = [None, -9]
        self.child.wait.return_value = -9

        with patch("src.process.os.killpg") as mock_killpg:
            with self.assertLogs("src.process", level="INFO") as logs:
                self.process.cleanup()

        mock_killpg.assert_called_once_with(
            1234,
            signal.SIGKILL,
        )

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 cleanup: SIGKILL sent (pid=1234)",
            index=0,
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 stopped (pid=1234, code=-9)",
            index=1,
        )

    def test_cleanup_logs_sigkill_failure(self):
        self.attach_child(ProcessState.RUNNING)

        with patch(
            "src.process.os.killpg",
            side_effect=PermissionError("Access denied"),
        ):
            with self.assertLogs("src.process", level="ERROR") as logs:
                self.process.cleanup()

        self.assertEqual(len(logs.records), 1)

        self.assert_log(
            logs,
            logging.ERROR,
            "worker_0 cleanup failed to send SIGKILL "
            "(pid=1234): Access denied",
        )

        self.child.wait.assert_not_called()

    def test_cleanup_logs_wait_timeout(self):
        self.attach_child(ProcessState.RUNNING)

        self.child.wait.side_effect = subprocess.TimeoutExpired(
            cmd="sleep 60",
            timeout=3,
        )

        with patch("src.process.os.killpg"):
            with self.assertLogs("src.process", level="INFO") as logs:
                self.process.cleanup()

        self.assertEqual(len(logs.records), 2)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 cleanup: SIGKILL sent (pid=1234)",
            index=0,
        )

        self.assert_log(
            logs,
            logging.ERROR,
            "worker_0 cleanup failed while waiting "
            "for termination (pid=1234)",
            index=1,
        )

        self.assertIn(
            "timed out after 3 seconds",
            logs.records[1].getMessage(),
        )


if __name__ == "__main__":
    unittest.main()
