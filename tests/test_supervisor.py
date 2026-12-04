
import os
import signal
import unittest

from time import monotonic, sleep
from unittest.mock import patch

from src.config import (
    DEFAULT_PROGRAM_CONFIG,
    ProgramConfig,
    TaskmasterConfig,
)
from src.process import ProcessState
from src.supervisor import Supervisor


def make_program(**overrides) -> ProgramConfig:
    values = {
        **DEFAULT_PROGRAM_CONFIG,
        "cmd": "/bin/sleep 60",
        "autostart": False,
        "starttime": 0,
        "stoptime": 1,
        "stopsignal": "SIGTERM",
        **overrides,
    }
    return ProgramConfig(**values)


class TestSupervisor(unittest.TestCase):

    def make_supervisor(self, **programs) -> Supervisor:
        supervisor = Supervisor(
            TaskmasterConfig(programs=programs)
        )
        self.addCleanup(supervisor.shutdown)
        return supervisor

    def wait_until(self, supervisor, condition, timeout=5):
        deadline = monotonic() + timeout

        while monotonic() < deadline:
            supervisor.update()

            if condition():
                return

            sleep(0.02)

        self.fail("Condition not reached before timeout")

    # ==========================================
    # Initialization
    # ==========================================

    def test_create_instances(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3),
            worker=make_program(numprocs=2),
        )

        self.assertEqual(len(supervisor.processes["web"]), 3)
        self.assertEqual(len(supervisor.processes["worker"]), 2)
        self.assertEqual(len(supervisor.runtime), 5)

    def test_instance_names_and_indexes(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        for index, process in enumerate(
            supervisor.processes["web"]
        ):
            self.assertEqual(process.name, "web")
            self.assertEqual(process.index, index)

    def test_initial_state(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        for process in supervisor.processes["web"]:
            self.assertEqual(process.state, ProcessState.STOPPED)
            self.assertIsNone(process.pid)

    def test_initial_runtime(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        runtime = supervisor.runtime["web:0"]

        self.assertFalse(runtime.desired_running)
        self.assertEqual(runtime.retries, 0)
        self.assertIsNone(runtime.next_start)

    # ==========================================
    # Target resolution
    # ==========================================

    def test_resolve_program(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        self.assertEqual(
            supervisor._resolve("web"),
            supervisor.processes["web"],
        )

    def test_resolve_instance(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        for index in range(3):
            self.assertEqual(
                supervisor._resolve(f"web:{index}"),
                [supervisor.processes["web"][index]],
            )

    def test_resolve_unknown_program(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        with self.assertRaises(ValueError):
            supervisor._resolve("unknown")

    def test_resolve_invalid_indexes(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        for target in (
            "web:-1",
            "web:3",
            "web:100",
            "web:abc",
            "web:",
        ):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    supervisor._resolve(target)

    # ==========================================
    # Start
    # ==========================================

    def test_start_program(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        self.assertTrue(supervisor.start("web"))

        pids = set()

        for process in supervisor.processes["web"]:
            self.assertIsNotNone(process.pid)
            self.assertEqual(process.state, ProcessState.RUNNING)
            pids.add(process.pid)

        self.assertEqual(len(pids), 3)

    def test_start_single_instance(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3)
        )

        self.assertTrue(supervisor.start("web:1"))

        self.assertIsNone(supervisor.processes["web"][0].pid)
        self.assertIsNotNone(supervisor.processes["web"][1].pid)
        self.assertIsNone(supervisor.processes["web"][2].pid)

    def test_double_start(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        self.assertTrue(supervisor.start("web"))

        process = supervisor.processes["web"][0]
        old_pid = process.pid

        self.assertFalse(supervisor.start("web"))
        self.assertEqual(process.pid, old_pid)

    def test_autostart(self):
        supervisor = self.make_supervisor(
            web=make_program(autostart=True),
            worker=make_program(autostart=False),
        )

        supervisor.start_all()

        self.assertIsNotNone(
            supervisor.processes["web"][0].pid
        )
        self.assertIsNone(
            supervisor.processes["worker"][0].pid
        )

    def test_failed_launch_is_accepted(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test"
            )
        )

        self.assertTrue(supervisor.start("broken"))

        process = supervisor.processes["broken"][0]
        runtime = supervisor.runtime["broken:0"]

        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertTrue(runtime.desired_running)

    # ==========================================
    # Stop
    # ==========================================

    def test_stop_program(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=2)
        )

        supervisor.start("web")

        self.assertTrue(supervisor.stop("web"))

        self.wait_until(
            supervisor,
            lambda: all(
                p.state == ProcessState.STOPPED
                for p in supervisor.processes["web"]
            ),
        )

        for runtime in supervisor.runtime.values():
            self.assertFalse(runtime.desired_running)

    def test_stop_single_instance(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=2)
        )

        supervisor.start("web")
        supervisor.stop("web:0")

        first, second = supervisor.processes["web"]

        self.wait_until(
            supervisor,
            lambda: first.state == ProcessState.STOPPED,
        )

        self.assertIsNotNone(second.pid)
        self.assertEqual(second.state, ProcessState.RUNNING)

    def test_stop_already_stopped(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        self.assertFalse(supervisor.stop("web"))

    def test_manual_stop_prevents_autorestart(self):
        supervisor = self.make_supervisor(
            web=make_program(autorestart="always")
        )

        supervisor.start("web")
        supervisor.stop("web")

        process = supervisor.processes["web"][0]

        self.wait_until(
            supervisor,
            lambda: process.state == ProcessState.STOPPED,
        )

        with patch(
            "src.supervisor.monotonic",
            return_value=monotonic() + 100,
        ):
            for _ in range(5):
                supervisor.update()

        self.assertIsNone(process.pid)
        self.assertEqual(process.state, ProcessState.STOPPED)

    def test_stop_cancels_backoff(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test"
            )
        )

        supervisor.start("broken")
        supervisor.update()

        self.assertTrue(supervisor.stop("broken"))

        process = supervisor.processes["broken"][0]
        runtime = supervisor.runtime["broken:0"]

        self.assertEqual(process.state, ProcessState.STOPPED)
        self.assertFalse(runtime.desired_running)
        self.assertIsNone(runtime.next_start)

    # ==========================================
    # Restart
    # ==========================================

    def test_restart_running_process(self):
        supervisor = self.make_supervisor(
            web=make_program(autorestart="never")
        )

        supervisor.start("web")

        process = supervisor.processes["web"][0]
        old_pid = process.pid

        self.assertTrue(supervisor.restart("web"))

        self.wait_until(
            supervisor,
            lambda: (
                process.pid is not None
                and process.pid != old_pid
                and process.state == ProcessState.RUNNING
            ),
        )

    def test_restart_stopped_process(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        self.assertTrue(supervisor.restart("web"))

        process = supervisor.processes["web"][0]

        self.assertIsNotNone(process.pid)
        self.assertEqual(process.state, ProcessState.RUNNING)

    def test_stop_cancels_pending_restart(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        supervisor.start("web")
        supervisor.restart("web")
        supervisor.stop("web")

        process = supervisor.processes["web"][0]

        self.wait_until(
            supervisor,
            lambda: process.state == ProcessState.STOPPED,
        )

        self.assertFalse(
            supervisor.runtime["web:0"].desired_running
        )
        self.assertIsNone(process.pid)

    # ==========================================
    # Automatic restart policies
    # ==========================================

    def test_autorestart_policies(self):
        cases = (
            ("always", 0, True),
            ("always", 1, True),
            ("never", 0, False),
            ("never", 1, False),
            ("unexpected", 0, False),
            ("unexpected", 1, True),
            ("unexpected", 2, False),
        )

        for policy, exit_code, should_restart in cases:
            with self.subTest(
                policy=policy,
                exit_code=exit_code,
            ):
                supervisor = self.make_supervisor(
                    worker=make_program(
                        cmd=f"/bin/sh -c 'exit {exit_code}'",
                        autorestart=policy,
                        exitcodes=[0, 2],
                    )
                )

                try:
                    supervisor.start("worker")

                    process = supervisor.processes["worker"][0]
                    runtime = supervisor.runtime["worker:0"]

                    self.wait_until(
                        supervisor,
                        lambda: process.state == ProcessState.EXITED,
                    )

                    self.assertEqual(process.exit_code, exit_code)

                    if should_restart:
                        self.assertTrue(runtime.desired_running)
                        self.assertIsNotNone(runtime.next_start)

                        with patch(
                            "src.supervisor.monotonic",
                            return_value=runtime.next_start + 1,
                        ):
                            supervisor.update()

                        self.assertIsNotNone(process.pid)
                    else:
                        self.assertFalse(runtime.desired_running)
                        self.assertIsNone(runtime.next_start)

                        supervisor.update()
                        self.assertIsNone(process.pid)
                finally:
                    supervisor.shutdown()

    def test_restart_after_sigkill(self):
        supervisor = self.make_supervisor(
            web=make_program(autorestart="unexpected")
        )

        supervisor.start("web")

        process = supervisor.processes["web"][0]
        runtime = supervisor.runtime["web:0"]
        old_pid = process.pid

        os.kill(old_pid, signal.SIGKILL)

        self.wait_until(
            supervisor,
            lambda: process.state == ProcessState.EXITED,
        )

        self.assertEqual(process.exit_code, -signal.SIGKILL)

        with patch(
            "src.supervisor.monotonic",
            return_value=runtime.next_start + 1,
        ):
            supervisor.update()

        self.assertIsNotNone(process.pid)
        self.assertNotEqual(process.pid, old_pid)

    # ==========================================
    # Startup failures and retries
    # ==========================================

    def test_no_startretries(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test",
                startretries=0,
            )
        )

        supervisor.start("broken")
        supervisor.update()

        process = supervisor.processes["broken"][0]
        runtime = supervisor.runtime["broken:0"]

        self.assertEqual(process.state, ProcessState.FATAL)
        self.assertEqual(runtime.retries, 0)
        self.assertFalse(runtime.desired_running)

    def test_retry_limit(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test",
                startretries=3,
            )
        )

        process = supervisor.processes["broken"][0]
        runtime = supervisor.runtime["broken:0"]

        with patch.object(
            process,
            "start",
            wraps=process.start,
        ) as launch:
            supervisor.start("broken")

            for expected_retries in range(1, 4):
                supervisor.update()

                self.assertIsNotNone(runtime.next_start)

                with patch(
                    "src.supervisor.monotonic",
                    return_value=runtime.next_start + 1,
                ):
                    supervisor.update()

                self.assertEqual(
                    runtime.retries,
                    expected_retries,
                )

            supervisor.update()

            self.assertEqual(process.state, ProcessState.FATAL)
            self.assertFalse(runtime.desired_running)
            self.assertEqual(launch.call_count, 4)

    def test_backoff_respects_delay(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test"
            )
        )

        supervisor.start("broken")
        supervisor.update()

        runtime = supervisor.runtime["broken:0"]

        with patch(
            "src.supervisor.monotonic",
            return_value=runtime.next_start - 0.1,
        ):
            supervisor.update()

        self.assertEqual(runtime.retries, 0)

    def test_early_exit_enters_backoff(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/bin/false",
                starttime=5,
                startretries=3,
            )
        )

        supervisor.start("broken")

        process = supervisor.processes["broken"][0]

        self.wait_until(
            supervisor,
            lambda: process.state == ProcessState.BACKOFF,
        )

        self.assertEqual(process.exit_code, 1)
        self.assertTrue(
            supervisor.runtime["broken:0"].desired_running
        )

    def test_early_expected_exit_enters_backoff(self):
        supervisor = self.make_supervisor(
            worker=make_program(
                cmd="/bin/true",
                starttime=5,
                autorestart="never",
                startretries=3,
            )
        )

        supervisor.start("worker")

        process = supervisor.processes["worker"][0]

        self.wait_until(
            supervisor,
            lambda: process.state == ProcessState.BACKOFF,
        )

        self.assertEqual(process.exit_code, 0)
        self.assertTrue(
            supervisor.runtime["worker:0"].desired_running
        )

    def test_manual_start_after_fatal(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test",
                startretries=0,
            )
        )

        supervisor.start("broken")
        supervisor.update()

        process = supervisor.processes["broken"][0]
        runtime = supervisor.runtime["broken:0"]

        self.assertEqual(process.state, ProcessState.FATAL)

        self.assertTrue(supervisor.start("broken"))
        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertTrue(runtime.desired_running)
        self.assertEqual(runtime.retries, 0)

    def test_running_resets_retries(self):
        supervisor = self.make_supervisor(
            web=make_program(starttime=1)
        )

        supervisor.start("web")

        process = supervisor.processes["web"][0]
        runtime = supervisor.runtime["web:0"]

        runtime.retries = 2

        self.wait_until(
            supervisor,
            lambda: process.state == ProcessState.RUNNING,
        )

        self.assertEqual(runtime.retries, 0)

    # ==========================================
    # Shutdown
    # ==========================================

    def test_shutdown_all_processes(self):
        supervisor = self.make_supervisor(
            web=make_program(numprocs=3),
            worker=make_program(numprocs=2),
        )

        supervisor.start("web")
        supervisor.start("worker")
        supervisor.shutdown()

        for instances in supervisor.processes.values():
            for process in instances:
                self.assertIsNone(process.process)
                self.assertIsNone(process.pid)
                self.assertEqual(
                    process.state,
                    ProcessState.STOPPED,
                )

        for runtime in supervisor.runtime.values():
            self.assertFalse(runtime.desired_running)

    def test_shutdown_without_processes(self):
        supervisor = self.make_supervisor(
            web=make_program()
        )

        supervisor.shutdown()

        self.assertIsNone(
            supervisor.processes["web"][0].pid
        )

    def test_shutdown_cancels_retries(self):
        supervisor = self.make_supervisor(
            broken=make_program(
                cmd="/nonexistent/taskmaster-test"
            )
        )

        supervisor.start("broken")
        supervisor.update()
        supervisor.shutdown()

        runtime = supervisor.runtime["broken:0"]

        self.assertFalse(runtime.desired_running)
        self.assertIsNone(runtime.next_start)


if __name__ == "__main__":
    unittest.main()
