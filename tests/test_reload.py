import os
import signal
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src.config import ProgramConfig, TaskmasterConfig
from src.process import ProcessState
from src.supervisor import Supervisor


class TestConfigDiff(unittest.TestCase):

    def setUp(self) -> None:
        self.program = ProgramConfig(
            cmd="/bin/sleep 600",
            numprocs=1,
            autostart=True,
            autorestart="unexpected",
            exitcodes=[0],
            starttime=1,
            startretries=3,
            stopsignal="SIGTERM",
            stoptime=10,
            stdout=None,
            stderr=None,
            env={},
            workingdir="/",
            umask=0o022,
        )

        self.config = TaskmasterConfig(
            programs={"worker": self.program}
        )
        self.supervisor = Supervisor(self.config)

    def test_unchanged_config(self):
        new_config = TaskmasterConfig(
            programs={"worker": replace(self.program)}
        )

        self.assertEqual(
            self.supervisor._diff_config(new_config),
            (set(), set(), set(), {"worker"}),
        )

    def test_added_program(self):
        new_config = TaskmasterConfig(
            programs={
                "worker": self.program,
                "server": self.program,
            }
        )

        self.assertEqual(
            self.supervisor._diff_config(new_config),
            ({"server"}, set(), set(), {"worker"}),
        )

    def test_removed_program(self):
        new_config = TaskmasterConfig(programs={})

        self.assertEqual(
            self.supervisor._diff_config(new_config),
            (set(), {"worker"}, set(), set()),
        )

    def test_modified_command(self):
        new_config = TaskmasterConfig(
            programs={
                "worker": replace(
                    self.program,
                    cmd="/bin/sleep 1200",
                )
            }
        )

        self.assertEqual(
            self.supervisor._diff_config(new_config),
            (set(), set(), {"worker"}, set()),
        )

    def test_increased_numprocs(self):
        new_config = TaskmasterConfig(
            programs={
                "worker": replace(self.program, numprocs=3)
            }
        )

        self.assertEqual(
            self.supervisor._diff_config(new_config),
            (set(), set(), {"worker"}, set()),
        )

    def test_decreased_numprocs(self):
        old_config = TaskmasterConfig(
            programs={
                "worker": replace(self.program, numprocs=3)
            }
        )

        supervisor = Supervisor(old_config)

        self.assertEqual(
            supervisor._diff_config(self.config),
            (set(), set(), {"worker"}, set()),
        )

    def test_modified_environment(self):
        new_config = TaskmasterConfig(
            programs={
                "worker": replace(
                    self.program,
                    env={"ANSWER": "42"},
                )
            }
        )

        self.assertEqual(
            self.supervisor._diff_config(new_config),
            (set(), set(), {"worker"}, set()),
        )

    def test_multiple_changes(self):
        old_config = TaskmasterConfig(
            programs={
                "worker": self.program,
                "server": self.program,
                "obsolete": self.program,
            }
        )

        new_config = TaskmasterConfig(
            programs={
                "worker": self.program,
                "server": replace(
                    self.program,
                    cmd="/bin/sleep 1200",
                ),
                "new_worker": self.program,
            }
        )

        supervisor = Supervisor(old_config)

        self.assertEqual(
            supervisor._diff_config(new_config),
            (
                {"new_worker"},
                {"obsolete"},
                {"server"},
                {"worker"},
            ),
        )

    def test_diff_has_no_side_effects(self):
        process = self.supervisor.processes["worker"][0]
        runtime = self.supervisor.runtime["worker:0"]

        runtime.desired_running = True
        runtime.retries = 2
        runtime.next_start = 42.0

        new_config = TaskmasterConfig(
            programs={
                "worker": replace(self.program, numprocs=3)
            }
        )

        self.supervisor._diff_config(new_config)

        self.assertIs(self.supervisor.config, self.config)
        self.assertEqual(
            len(self.supervisor.processes["worker"]), 1
        )
        self.assertIs(
            self.supervisor.processes["worker"][0], process
        )
        self.assertIs(
            self.supervisor.runtime["worker:0"], runtime
        )

        self.assertTrue(runtime.desired_running)
        self.assertEqual(runtime.retries, 2)
        self.assertEqual(runtime.next_start, 42.0)
        self.assertIsNone(process.process)


class TestProcessRetirement(unittest.TestCase):

    def setUp(self) -> None:
        self.program = ProgramConfig(
            cmd="/bin/sleep 600",
            numprocs=1,
            autostart=True,
            autorestart="always",
            exitcodes=[0],
            starttime=0,
            startretries=3,
            stopsignal="SIGTERM",
            stoptime=1,
            stdout=None,
            stderr=None,
            env={},
            workingdir="/",
            umask=0o022,
        )

        self.config = TaskmasterConfig(
            programs={"worker": self.program}
        )
        self.supervisor = Supervisor(self.config)
        self.process = self.supervisor.processes["worker"][0]

        self.addCleanup(self.supervisor.shutdown)
        self.addCleanup(self.process.cleanup)

    def retire_worker(self) -> None:
        self.supervisor._retire_process(self.process)
        del self.supervisor.processes["worker"]

    def wait_until(self, condition, timeout=3.0):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.01)

        self.fail("Condition not reached before timeout")

    def test_retire_stopped_process(self):
        self.retire_worker()

        self.assertNotIn(
            "worker:0", self.supervisor.runtime
        )
        self.assertEqual(self.supervisor.retiring, [])
        self.assertEqual(
            self.process.state, ProcessState.STOPPED
        )

    def test_retire_running_process(self):
        self.supervisor.start("worker")
        self.assertIsNotNone(self.process.process)

        self.retire_worker()

        self.assertNotIn(
            "worker:0", self.supervisor.runtime
        )
        self.assertIn(
            self.process.state,
            (ProcessState.STOPPING, ProcessState.STOPPED),
        )

        def finished():
            self.supervisor.update()
            return not self.supervisor.retiring

        self.wait_until(finished)

        self.assertIsNone(self.process.process)

    def test_retire_backoff_process(self):
        runtime = self.supervisor.runtime["worker:0"]

        self.process.state = ProcessState.BACKOFF
        runtime.desired_running = True
        runtime.retries = 2
        runtime.next_start = time.monotonic() + 10

        self.retire_worker()

        self.assertNotIn(
            "worker:0", self.supervisor.runtime
        )
        self.assertEqual(self.supervisor.retiring, [])
        self.assertEqual(
            self.process.state, ProcessState.STOPPED
        )

        with patch.object(self.process, "start") as start:
            self.supervisor.update()
            start.assert_not_called()

    def test_retire_already_stopping_process(self):
        self.supervisor.start("worker")

        with patch("src.process.os.killpg"):
            self.assertTrue(self.process.stop())

            original_stop_time = self.process.stop_time

            self.retire_worker()

            self.assertIn(
                self.process, self.supervisor.retiring
            )
            self.assertEqual(
                self.process.stop_time, original_stop_time
            )

    def test_retire_failed_stop(self):
        self.supervisor.start("worker")

        with patch(
            "src.process.os.killpg",
            side_effect=PermissionError("Signal denied"),
        ):
            self.retire_worker()

        self.assertIn(
            self.process, self.supervisor.retiring
        )
        self.assertEqual(
            self.process.state, ProcessState.RUNNING
        )
        self.assertIsNone(self.process.stop_time)

    def test_update_retries_failed_stop(self):
        self.supervisor.start("worker")

        with patch(
            "src.process.os.killpg",
            side_effect=PermissionError("Signal denied"),
        ):
            self.retire_worker()

        with patch("src.process.os.killpg") as killpg:
            self.supervisor.update()

            killpg.assert_called_once_with(
                self.process.process.pid,
                signal.SIGTERM,
            )

        self.assertEqual(
            self.process.state, ProcessState.STOPPING
        )
        self.assertIsNotNone(self.process.stop_time)
        self.assertIn(
            self.process, self.supervisor.retiring
        )

    def test_update_keeps_stopping_process(self):
        self.supervisor.start("worker")

        with patch("src.process.os.killpg"):
            self.retire_worker()
            self.supervisor.update()

        self.assertIn(
            self.process, self.supervisor.retiring
        )
        self.assertIsNotNone(self.process.process)
        self.assertEqual(
            self.process.state, ProcessState.STOPPING
        )

    def test_retired_process_is_never_restarted(self):
        self.supervisor.start("worker")
        self.retire_worker()

        with patch.object(self.process, "start") as start:

            def finished():
                self.supervisor.update()
                return not self.supervisor.retiring

            self.wait_until(finished)

            for _ in range(5):
                self.supervisor.update()

            start.assert_not_called()

        self.assertIsNone(self.process.process)

    def test_multiple_retired_processes(self):
        config = TaskmasterConfig(
            programs={
                "worker": replace(self.program, numprocs=3)
            }
        )

        supervisor = Supervisor(config)
        self.addCleanup(supervisor.shutdown)

        supervisor.start_all()
        instances = supervisor.processes["worker"][:]

        for process in instances:
            self.addCleanup(process.cleanup)

        with patch("src.process.os.killpg"):
            for process in instances:
                supervisor._retire_process(process)

            del supervisor.processes["worker"]

            supervisor.update()

        self.assertEqual(
            supervisor.retiring, instances
        )
        self.assertEqual(supervisor.runtime, {})

        for process in instances:
            process.cleanup()

        supervisor.update()

        self.assertEqual(supervisor.retiring, [])

    def test_retired_process_respects_stop_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            ready = Path(directory) / "ready"
            script = Path(directory) / "worker.py"

            script.write_text(
                "import signal\n"
                "import time\n"
                "from pathlib import Path\n"
                "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"Path({str(ready)!r}).touch()\n"
                "time.sleep(600)\n"
            )

            self.process.config = replace(
                self.program,
                cmd=f"{sys.executable} {script}",
                stoptime=5,
            )

            self.supervisor.start("worker")

            self.wait_until(ready.exists)

            self.retire_worker()

            self.supervisor.update()

            self.assertIsNotNone(self.process.process)
            self.assertFalse(self.process.kill_sent)
            self.assertIn(
                self.process, self.supervisor.retiring
            )

            with patch(
                "src.process.time.monotonic",
                return_value=self.process.stop_time + 5.1,
            ):
                self.supervisor.update()

            self.assertTrue(self.process.kill_sent)

            def finished():
                self.supervisor.update()
                return not self.supervisor.retiring

            self.wait_until(finished)

            self.assertIsNone(self.process.process)
            self.assertEqual(
                self.process.exit_code,
                -signal.SIGKILL,
            )

    def test_active_process_monitored_during_retirement(self):
        config = TaskmasterConfig(
            programs={
                "worker": self.program,
                "server": self.program,
            }
        )

        supervisor = Supervisor(config)
        self.addCleanup(supervisor.shutdown)

        supervisor.start_all()

        worker = supervisor.processes["worker"][0]
        server = supervisor.processes["server"][0]

        self.addCleanup(worker.cleanup)
        self.addCleanup(server.cleanup)

        with patch("src.process.os.killpg"):
            supervisor._retire_process(worker)
            del supervisor.processes["worker"]

            with patch.object(
                server, "update", wraps=server.update
            ) as update:
                supervisor.update()
                update.assert_called_once()

            self.assertIn(worker, supervisor.retiring)
            self.assertIsNotNone(server.process)

    def test_shutdown_cleans_retired_process(self):
        self.supervisor.start("worker")

        with patch("src.process.os.killpg"):
            self.retire_worker()

        self.assertIn(
            self.process, self.supervisor.retiring
        )

        self.supervisor.shutdown()

        self.assertIsNone(self.process.process)

if __name__ == "__main__":
    unittest.main()