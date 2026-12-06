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


class TestApplyConfig(unittest.TestCase):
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
        self.addCleanup(self.supervisor.shutdown)

    def apply(self, programs):
        config = TaskmasterConfig(programs=programs)
        self.supervisor.apply_config(config)
        return config

    def wait_until(self, condition, timeout=5.0):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            self.supervisor.update()

            if condition():
                return

            time.sleep(0.01)

        self.fail("Condition not reached before timeout")

    def test_unchanged_program_keeps_pid_and_objects(self):
        self.supervisor.start_all()

        process = self.supervisor.processes["worker"][0]
        runtime = self.supervisor.runtime["worker:0"]
        pid = process.pid

        self.assertIsNotNone(pid)

        self.apply({"worker": replace(self.program)})
        self.supervisor.update()

        self.assertIs(
            self.supervisor.processes["worker"][0], process
        )
        self.assertIs(
            self.supervisor.runtime["worker:0"], runtime
        )
        self.assertEqual(process.pid, pid)
        self.assertEqual(self.supervisor.retiring, [])

    def test_unchanged_backoff_keeps_runtime(self):
        process = self.supervisor.processes["worker"][0]
        runtime = self.supervisor.runtime["worker:0"]

        process.state = ProcessState.BACKOFF
        runtime.desired_running = True
        runtime.retries = 2
        runtime.next_start = time.monotonic() + 100
        next_start = runtime.next_start

        self.apply({"worker": replace(self.program)})

        self.assertIs(
            self.supervisor.runtime["worker:0"], runtime
        )
        self.assertEqual(runtime.retries, 2)
        self.assertEqual(runtime.next_start, next_start)
        self.assertTrue(runtime.desired_running)
        self.assertEqual(
            process.state, ProcessState.BACKOFF
        )

    def test_unchanged_manually_stopped_program(self):
        self.supervisor.start_all()
        self.supervisor.stop("worker")

        process = self.supervisor.processes["worker"][0]

        self.wait_until(
            lambda: process.process is None
        )

        self.apply({
            "worker": self.program,
            "server": self.program,
        })

        self.supervisor.update()

        self.assertIsNone(process.process)
        self.assertFalse(
            self.supervisor.runtime["worker:0"].desired_running
        )
        self.assertEqual(
            process.state, ProcessState.STOPPED
        )

    def test_add_program_with_autostart(self):
        config = self.apply({
            "worker": self.program,
            "server": self.program,
        })

        self.assertIs(self.supervisor.config, config)
        self.assertIn("server", self.supervisor.processes)
        self.assertTrue(
            self.supervisor.runtime["server:0"].desired_running
        )

        self.supervisor.update()

        server = self.supervisor.processes["server"][0]

        self.assertIsNotNone(server.pid)
        self.assertEqual(
            server.state, ProcessState.RUNNING
        )

    def test_add_program_without_autostart(self):
        self.apply({
            "worker": self.program,
            "server": replace(
                self.program, autostart=False
            ),
        })

        self.supervisor.update()

        server = self.supervisor.processes["server"][0]

        self.assertIsNone(server.process)
        self.assertFalse(
            self.supervisor.runtime["server:0"].desired_running
        )
        self.assertEqual(
            server.state, ProcessState.STOPPED
        )

    def test_remove_running_program(self):
        self.supervisor.start_all()

        process = self.supervisor.processes["worker"][0]
        self.addCleanup(process.cleanup)

        self.apply({})

        self.assertNotIn(
            "worker", self.supervisor.processes
        )
        self.assertNotIn(
            "worker:0", self.supervisor.runtime
        )

        self.wait_until(
            lambda: process.process is None
            and not self.supervisor.retiring
        )

    def test_increase_numprocs_preserves_existing_instance(self):
        self.supervisor.start_all()

        process = self.supervisor.processes["worker"][0]
        runtime = self.supervisor.runtime["worker:0"]
        pid = process.pid

        self.assertIsNotNone(pid)

        new_program = replace(self.program, numprocs=3)

        self.apply({"worker": new_program})
        self.supervisor.update()

        instances = self.supervisor.processes["worker"]

        self.assertEqual(len(instances), 3)
        self.assertIs(instances[0], process)
        self.assertEqual(instances[0].pid, pid)
        self.assertIs(
            self.supervisor.runtime["worker:0"], runtime
        )

        for index, instance in enumerate(instances):
            self.assertEqual(instance.index, index)
            self.assertIs(instance.config, new_program)
            self.assertIsNotNone(instance.pid)

        self.assertEqual(self.supervisor.retiring, [])

    def test_decrease_numprocs_preserves_remaining_instance(self):
        self.apply({
            "worker": replace(self.program, numprocs=3)
        })

        self.supervisor.start_all()

        instances = self.supervisor.processes["worker"][:]
        first = instances[0]
        pid = first.pid

        self.assertIsNotNone(pid)

        for process in instances:
            self.addCleanup(process.cleanup)

        self.apply({"worker": self.program})

        self.assertEqual(
            len(self.supervisor.processes["worker"]), 1
        )
        self.assertIs(
            self.supervisor.processes["worker"][0], first
        )
        self.assertEqual(first.pid, pid)

        self.assertNotIn(
            "worker:1", self.supervisor.runtime
        )
        self.assertNotIn(
            "worker:2", self.supervisor.runtime
        )

        self.wait_until(
            lambda: not self.supervisor.retiring
        )

        self.assertIsNone(instances[1].process)
        self.assertIsNone(instances[2].process)
        self.assertEqual(first.pid, pid)

    def test_modified_program_is_replaced(self):
        self.supervisor.start_all()

        old_process = self.supervisor.processes["worker"][0]
        old_runtime = self.supervisor.runtime["worker:0"]

        self.addCleanup(old_process.cleanup)

        new_program = replace(
            self.program, cmd="/bin/sleep 900"
        )

        self.apply({"worker": new_program})

        new_process = self.supervisor.processes["worker"][0]

        self.assertIsNot(new_process, old_process)
        self.assertIsNot(
            self.supervisor.runtime["worker:0"],
            old_runtime,
        )
        self.assertIs(new_process.config, new_program)

        self.wait_until(
            lambda: new_process.pid is not None
        )

        self.assertIsNone(old_process.process)
        self.assertEqual(self.supervisor.retiring, [])

    def test_modified_program_preserves_stopped_intention(self):
        self.supervisor.start_all()
        self.supervisor.stop("worker")

        old_process = self.supervisor.processes["worker"][0]

        self.wait_until(
            lambda: old_process.process is None
        )

        self.apply({
            "worker": replace(
                self.program, cmd="/bin/sleep 900"
            ),
        })

        self.supervisor.update()

        new_process = self.supervisor.processes["worker"][0]

        self.assertIsNot(new_process, old_process)
        self.assertIsNone(new_process.process)
        self.assertFalse(
            self.supervisor.runtime["worker:0"].desired_running
        )

    def test_modified_program_with_additional_instances(self):
        self.supervisor.start_all()

        old_process = self.supervisor.processes["worker"][0]
        self.addCleanup(old_process.cleanup)

        self.apply({
            "worker": replace(
                self.program,
                cmd="/bin/sleep 900",
                numprocs=3,
                autostart=False,
            ),
        })

        instances = self.supervisor.processes["worker"]

        self.assertEqual(len(instances), 3)
        self.assertIsNot(instances[0], old_process)

        self.assertTrue(
            self.supervisor.runtime["worker:0"].desired_running
        )
        self.assertFalse(
            self.supervisor.runtime["worker:1"].desired_running
        )
        self.assertFalse(
            self.supervisor.runtime["worker:2"].desired_running
        )

        self.wait_until(
            lambda: instances[0].pid is not None
        )

        self.assertIsNone(instances[1].process)
        self.assertIsNone(instances[2].process)

    def test_replacement_waits_for_retiring_process(self):
        self.supervisor.start_all()

        old_process = self.supervisor.processes["worker"][0]
        self.addCleanup(old_process.cleanup)

        with patch("src.process.os.killpg"):
            self.apply({
                "worker": replace(
                    self.program, cmd="/bin/sleep 900"
                ),
            })

            new_process = self.supervisor.processes["worker"][0]

            with patch.object(new_process, "start") as start:
                self.supervisor.update()
                start.assert_not_called()

            self.assertIsNone(new_process.process)
            self.assertEqual(
                new_process.state, ProcessState.STOPPED
            )
            self.assertTrue(
                self.supervisor.runtime["worker:0"].desired_running
            )
            self.assertIn(
                old_process, self.supervisor.retiring
            )

        old_process.cleanup()

        self.wait_until(
            lambda: new_process.pid is not None
        )

    def test_backoff_does_not_consume_retries_during_retirement(self):
        self.apply({
            "worker": replace(self.program, numprocs=2)
        })

        self.supervisor.start_all()

        first, second = self.supervisor.processes["worker"]

        self.addCleanup(second.cleanup)

        first.cleanup()
        self.assertIsNone(first.process)

        first.state = ProcessState.BACKOFF

        runtime = self.supervisor.runtime["worker:0"]
        runtime.desired_running = True
        runtime.retries = 1
        runtime.next_start = time.monotonic() - 1
        next_start = runtime.next_start

        with patch("src.process.os.killpg"):
            self.apply({"worker": self.program})

            with patch.object(first, "start") as start:
                for _ in range(10):
                    self.supervisor.update()

                start.assert_not_called()

            self.assertEqual(runtime.retries, 1)
            self.assertEqual(runtime.next_start, next_start)
            self.assertEqual(
                first.state, ProcessState.BACKOFF
            )
            self.assertTrue(runtime.desired_running)

        second.cleanup()

        self.wait_until(
            lambda: first.pid is not None
        )

    def check_manual_action_during_retirement(self, action):
        program = replace(
            self.program,
            numprocs=2,
            autorestart="never",
        )

        self.apply({"worker": program})
        self.supervisor.start_all()

        first, second = self.supervisor.processes["worker"]
        self.addCleanup(second.cleanup)

        first.cleanup()
        self.assertIsNone(first.process)

        first.state = ProcessState.EXITED
        first.exit_code = 0

        runtime = self.supervisor.runtime["worker:0"]
        runtime.desired_running = False

        with patch("src.process.os.killpg"):
            self.apply({
                "worker": replace(program, numprocs=1)
            })

            self.assertTrue(action("worker:0"))

            for _ in range(5):
                self.supervisor.update()

            self.assertIsNone(first.process)
            self.assertTrue(runtime.desired_running)
            self.assertEqual(
                first.state, ProcessState.STOPPED
            )

        second.cleanup()

        self.wait_until(
            lambda: first.pid is not None
        )

    def test_manual_start_during_retirement(self):
        self.check_manual_action_during_retirement(
            self.supervisor.start
        )

    def test_manual_restart_during_retirement(self):
        self.check_manual_action_during_retirement(
            self.supervisor.restart
        )

    def test_stop_cancels_pending_replacement(self):
        self.supervisor.start_all()

        old_process = self.supervisor.processes["worker"][0]
        self.addCleanup(old_process.cleanup)

        with patch("src.process.os.killpg"):
            self.apply({
                "worker": replace(
                    self.program, cmd="/bin/sleep 900"
                ),
            })

            new_process = self.supervisor.processes["worker"][0]

            self.assertTrue(
                self.supervisor.stop("worker")
            )

            self.supervisor.update()

        old_process.cleanup()
        self.supervisor.update()
        self.supervisor.update()

        self.assertIsNone(new_process.process)
        self.assertFalse(
            self.supervisor.runtime["worker:0"].desired_running
        )

    def test_successive_reloads_during_retirement(self):
        self.supervisor.start_all()

        old_process = self.supervisor.processes["worker"][0]
        self.addCleanup(old_process.cleanup)

        with patch("src.process.os.killpg"):
            self.apply({
                "worker": replace(
                    self.program, cmd="/bin/sleep 900"
                ),
            })

            intermediate = self.supervisor.processes["worker"][0]

            self.supervisor.update()

            self.apply({
                "worker": replace(
                    self.program, cmd="/bin/sleep 1200"
                ),
            })

            latest = self.supervisor.processes["worker"][0]

            self.assertIsNot(latest, intermediate)
            self.assertIsNone(intermediate.process)
            self.assertEqual(
                self.supervisor.retiring, [old_process]
            )

            self.supervisor.update()

            self.assertIsNone(latest.process)
            self.assertEqual(
                set(self.supervisor.runtime),
                {"worker:0"},
            )

        old_process.cleanup()

        self.wait_until(
            lambda: latest.pid is not None
        )

        self.assertEqual(
            latest.config.cmd, "/bin/sleep 1200"
        )
        self.assertEqual(self.supervisor.retiring, [])


if __name__ == "__main__":
    unittest.main()