
import logging
import unittest
from dataclasses import dataclass, replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.process import ManagedProcess, ProcessState
from src.supervisor import Supervisor


@dataclass
class FakeProgramConfig:
    cmd: str = "sleep 60"
    numprocs: int = 1
    autostart: bool = True
    autorestart: str = "unexpected"
    exitcodes: tuple[int, ...] = (0,)
    startretries: int = 3
    starttime: int = 5
    stoptime: int = 10


class TestSupervisorLogging(unittest.TestCase):

    def setUp(self):
        self.config = FakeProgramConfig()

        self.supervisor = Supervisor(
            SimpleNamespace(programs={"worker": self.config})
        )

        self.process = self.supervisor.processes["worker"][0]
        self.runtime = self.supervisor.runtime["worker:0"]

    def assert_log(self, logs, level, message):
        matching = [
            record
            for record in logs.records
            if record.levelno == level
            and record.name == "src.supervisor"
            and message in record.getMessage()
        ]

        self.assertEqual(
            len(matching),
            1,
            f"Expected exactly one log: {message}\n"
            f"Actual logs: {logs.output}",
        )

    def test_start_all_logs_autostart(self):
        with patch.object(self.supervisor, "start") as mock_start:
            with self.assertLogs("src.supervisor", level="INFO") as logs:
                self.supervisor.start_all()

        mock_start.assert_called_once_with("worker")

        self.assert_log(
            logs,
            logging.INFO,
            "Starting autostart programs",
        )

    def test_start_logs_request(self):
        with patch.object(self.supervisor, "_launch") as mock_launch:
            with self.assertLogs("src.supervisor", level="INFO") as logs:
                result = self.supervisor.start("worker")

        self.assertTrue(result)
        self.assertTrue(self.runtime.desired_running)

        mock_launch.assert_called_once_with(
            self.process,
            self.runtime,
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 start requested",
        )

    def test_stop_logs_request(self):
        self.runtime.desired_running = True
        self.runtime.next_start = 100.0
        self.process.state = ProcessState.BACKOFF

        with self.assertLogs("src.supervisor", level="INFO") as logs:
            result = self.supervisor.stop("worker")

        self.assertTrue(result)
        self.assertFalse(self.runtime.desired_running)
        self.assertIsNone(self.runtime.next_start)
        self.assertEqual(self.process.state, ProcessState.STOPPED)

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 stop requested",
        )

    def test_restart_logs_request(self):
        with patch.object(self.supervisor, "_launch") as mock_launch:
            with self.assertLogs("src.supervisor", level="INFO") as logs:
                result = self.supervisor.restart("worker")

        self.assertTrue(result)
        self.assertTrue(self.runtime.desired_running)

        mock_launch.assert_called_once_with(
            self.process,
            self.runtime,
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 restart requested",
        )

    def test_shutdown_logs_beginning_and_completion(self):
        with self.assertLogs("src.supervisor", level="INFO") as logs:
            self.supervisor.shutdown()

        self.assertEqual(len(logs.records), 2)

        self.assertEqual(
            logs.records[0].getMessage(),
            "Supervisor shutting down",
        )

        self.assertEqual(
            logs.records[1].getMessage(),
            "Supervisor shutdown procedure completed",
        )

    def test_backoff_logs_retry_schedule_once(self):
        self.process.state = ProcessState.BACKOFF
        self.runtime.desired_running = True

        with patch("src.supervisor.monotonic", return_value=100.0):
            with self.assertLogs("src.supervisor", level="INFO") as logs:
                self.supervisor.update()

            self.assertEqual(self.runtime.next_start, 101.0)

            with self.assertNoLogs("src.supervisor", level="DEBUG"):
                for _ in range(10):
                    self.supervisor.update()

        self.assert_log(
            logs,
            logging.WARNING,
            "worker_0 startup retry scheduled in 1s (attempt=1/3)",
        )

    def test_backoff_logs_retry_execution(self):
        self.process.state = ProcessState.BACKOFF
        self.runtime.desired_running = True
        self.runtime.retries = 1
        self.runtime.next_start = 102.0

        with (
            patch("src.supervisor.monotonic", return_value=102.0),
            patch.object(self.supervisor, "_launch") as mock_launch,
        ):
            with self.assertLogs("src.supervisor", level="INFO") as logs:
                self.supervisor.update()

        self.assertEqual(self.runtime.retries, 2)

        mock_launch.assert_called_once_with(
            self.process,
            self.runtime,
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 retrying startup (attempt=2/3)",
        )

    def test_fatal_logged_only_once(self):
        self.process.state = ProcessState.BACKOFF
        self.runtime.desired_running = True
        self.runtime.retries = 3

        with self.assertLogs("src.supervisor", level="INFO") as logs:
            self.supervisor.update()

        self.assertEqual(self.process.state, ProcessState.FATAL)
        self.assertFalse(self.runtime.desired_running)
        self.assertIsNone(self.runtime.next_start)

        self.assert_log(
            logs,
            logging.ERROR,
            "worker_0 entered FATAL state after 3 restart attempts (max=3)",
        )

        with self.assertNoLogs("src.supervisor", level="DEBUG"):
            for _ in range(10):
                self.supervisor.update()

    def test_exit_policies_and_log_levels(self):
        cases = [
            ("never", 0, False),
            ("never", 1, False),
            ("always", 0, True),
            ("always", 1, True),
            ("unexpected", 0, False),
            ("unexpected", 1, True),
        ]

        for policy, exit_code, should_restart in cases:
            with self.subTest(
                policy=policy,
                exit_code=exit_code,
            ):
                self.process.config = replace(
                    self.config,
                    autorestart=policy,
                )

                self.process.state = ProcessState.EXITED
                self.process.exit_code = exit_code
                self.runtime.desired_running = True
                self.runtime.next_start = None

                with patch(
                    "src.supervisor.monotonic",
                    return_value=100.0,
                ):
                    with self.assertLogs(
                        "src.supervisor",
                        level="INFO",
                    ) as logs:
                        self.supervisor.update()

                    with self.assertNoLogs(
                        "src.supervisor",
                        level="DEBUG",
                    ):
                        for _ in range(10):
                            self.supervisor.update()

                self.assertEqual(len(logs.records), 2)

                if exit_code == 0:
                    self.assert_log(
                        logs,
                        logging.INFO,
                        "worker_0 exited as expected (code=0)",
                    )
                else:
                    self.assert_log(
                        logs,
                        logging.WARNING,
                        "worker_0 exited unexpectedly (code=1)",
                    )

                if should_restart:
                    self.assertTrue(self.runtime.desired_running)
                    self.assertEqual(self.runtime.next_start, 101.0)

                    self.assert_log(
                        logs,
                        logging.INFO,
                        "worker_0 automatic restart scheduled "
                        f"in 1s (autorestart={policy})",
                    )
                else:
                    self.assertFalse(self.runtime.desired_running)
                    self.assertIsNone(self.runtime.next_start)

                    self.assert_log(
                        logs,
                        logging.INFO,
                        f"worker_0 will not restart (autorestart={policy})",
                    )

    def test_automatic_restart_execution_logged(self):
        self.process.state = ProcessState.EXITED
        self.process.exit_code = 1
        self.runtime.desired_running = True
        self.runtime.next_start = 101.0

        with (
            patch("src.supervisor.monotonic", return_value=101.0),
            patch.object(self.supervisor, "_launch") as mock_launch,
        ):
            with self.assertLogs("src.supervisor", level="INFO") as logs:
                self.supervisor.update()

        mock_launch.assert_called_once_with(
            self.process,
            self.runtime,
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 attempting automatic restart",
        )

    def test_automatic_restart_waits_for_retiring_process(self):
        self.process.state = ProcessState.EXITED
        self.process.exit_code = 1
        self.runtime.desired_running = True
        self.runtime.next_start = 101.0

        with (
            patch("src.supervisor.monotonic", return_value=105.0),
            patch.object(
                self.supervisor,
                "_has_retiring_process",
                return_value=True,
            ) as mock_retiring,
            patch.object(self.supervisor, "_launch") as mock_launch,
        ):
            with self.assertNoLogs("src.supervisor", level="DEBUG"):
                for _ in range(10):
                    self.supervisor.update()

            mock_launch.assert_not_called()
            self.assertEqual(self.runtime.next_start, 101.0)

            mock_retiring.return_value = False

            with self.assertLogs("src.supervisor", level="INFO") as logs:
                self.supervisor.update()

        mock_launch.assert_called_once_with(
            self.process,
            self.runtime,
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 attempting automatic restart",
        )

    def test_reload_logs_added_removed_unchanged_programs(self):
        supervisor = Supervisor(
            SimpleNamespace(
                programs={
                    "worker": self.config,
                    "database": self.config,
                }
            )
        )

        database = supervisor.processes["database"][0]

        new_config = SimpleNamespace(
            programs={
                "database": self.config,
                "redis": replace(self.config, numprocs=2),
            }
        )

        with self.assertLogs("src.supervisor", level="DEBUG") as logs:
            supervisor.apply_config(new_config)

        self.assert_log(
            logs,
            logging.INFO,
            "Applying configuration changes "
            "(added=1, removed=1, modified=0, unchanged=1)",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "Program 'worker' removed from configuration",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 retired from supervision",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "Program 'redis' added to configuration "
            "(numprocs=2, autostart=True)",
        )

        self.assert_log(
            logs,
            logging.DEBUG,
            "Program 'database' unchanged, preserving existing instances",
        )

        self.assertNotIn("worker", supervisor.processes)
        self.assertEqual(len(supervisor.processes["redis"]), 2)

        self.assertIs(
            supervisor.processes["database"][0],
            database,
        )

    def test_reload_logs_resize_and_retired_instances(self):
        supervisor = Supervisor(
            SimpleNamespace(
                programs={
                    "worker": replace(self.config, numprocs=4),
                }
            )
        )

        preserved_instances = supervisor.processes["worker"][:2]

        new_config = SimpleNamespace(
            programs={
                "worker": replace(self.config, numprocs=2),
            }
        )

        with self.assertLogs("src.supervisor", level="INFO") as logs:
            supervisor.apply_config(new_config)

        self.assert_log(
            logs,
            logging.INFO,
            "Program 'worker' resizing from 4 to 2 instances",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_2 retired from supervision",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_3 retired from supervision",
        )

        self.assertEqual(
            supervisor.processes["worker"],
            preserved_instances,
        )

    def test_reload_logs_replacement_of_modified_program(self):
        old_process = self.process
        self.runtime.desired_running = True

        new_config = SimpleNamespace(
            programs={
                "worker": replace(self.config, cmd="sleep 120"),
            }
        )

        with self.assertLogs("src.supervisor", level="INFO") as logs:
            self.supervisor.apply_config(new_config)

        self.assert_log(
            logs,
            logging.INFO,
            "Applying configuration changes "
            "(added=0, removed=0, modified=1, unchanged=0)",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "Program 'worker' configuration modified, replacing instances",
        )

        self.assert_log(
            logs,
            logging.INFO,
            "worker_0 retired from supervision",
        )

        messages = [
            record.getMessage()
            for record in logs.records
        ]

        self.assertFalse(
            any("removed from configuration" in msg for msg in messages)
        )

        self.assertFalse(
            any("added to configuration" in msg for msg in messages)
        )

        self.assertIsNot(
            self.supervisor.processes["worker"][0],
            old_process,
        )

        self.assertTrue(
            self.supervisor.runtime["worker:0"].desired_running
        )


if __name__ == "__main__":
    unittest.main()
