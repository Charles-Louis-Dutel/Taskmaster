
import os
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(
    0,
    str(Path(__file__).resolve().parents[1] / "src"),
)

from config import ProgramConfig
from process import ManagedProcess, ProcessState


class TestManagedProcess(unittest.TestCase):

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.directory = Path(self.tempdir.name)

        self.config = ProgramConfig(
            cmd="/bin/sleep 10",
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

    # Helpers

    def make_process(self, **kwargs):
        config = replace(self.config, **kwargs)
        process = ManagedProcess("test", config)

        self.addCleanup(self.cleanup_process, process)

        return process

    def cleanup_process(self, process):
        child = process.process

        try:
            process.cleanup()
        finally:
            if child is not None and child.poll() is None:
                child.kill()
                child.wait(timeout=3)

            process.poll()

    def wait_for_exit(self, process, timeout=5):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            code = process.poll()

            if code is not None:
                return code

            time.sleep(0.01)

        self.fail("Process did not exit before timeout")

    def python_command(self, code):
        return shlex.join([
            sys.executable,
            "-c",
            code,
        ])

    # Initial state and launch

    def test_initial_state(self):
        process = self.make_process()

        self.assertEqual(process.state, ProcessState.STOPPED)
        self.assertIsNone(process.pid)
        self.assertIsNone(process.process)
        self.assertIsNone(process.start_time)
        self.assertIsNone(process.stop_time)
        self.assertIsNone(process.exit_code)
        self.assertIsNone(process.error)

    def test_start_process(self):
        process = self.make_process()

        self.assertTrue(process.start())
        self.assertIsNotNone(process.pid)
        self.assertGreater(process.pid, 0)
        self.assertNotEqual(process.pid, os.getpid())
        self.assertEqual(process.state, ProcessState.STARTING)
        self.assertIsNotNone(process.start_time)
        self.assertIsNone(process.poll())

    def test_start_twice(self):
        process = self.make_process()

        self.assertTrue(process.start())
        pid = process.pid

        self.assertFalse(process.start())
        self.assertEqual(process.pid, pid)

    # Exit codes

    def test_exit_code_zero(self):
        process = self.make_process(
            cmd="/bin/true",
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)
        self.assertEqual(process.exit_code, 0)
        self.assertEqual(process.state, ProcessState.EXITED)
        self.assertIsNone(process.pid)

    def test_exit_code_nonzero(self):
        process = self.make_process(
            cmd=self.python_command("raise SystemExit(42)"),
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 42)
        self.assertEqual(process.exit_code, 42)

    def test_poll_after_exit(self):
        process = self.make_process(
            cmd="/bin/false",
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 1)

        for _ in range(5):
            self.assertEqual(process.poll(), 1)
            self.assertEqual(process.state, ProcessState.EXITED)
            self.assertIsNone(process.process)

    def test_restart_after_exit(self):
        process = self.make_process(
            cmd="/bin/true",
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)

        self.assertTrue(process.start())
        self.assertIsNone(process.exit_code)
        self.assertIsNone(process.error)
        self.assertEqual(self.wait_for_exit(process), 0)

    # Launch failures

    def test_invalid_command(self):
        process = self.make_process(
            cmd="/nonexistent/taskmaster/program",
        )

        self.assertFalse(process.start())
        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertIsInstance(process.error, str)
        self.assertIsNone(process.pid)
        self.assertIsNone(process.process)

    def test_empty_command(self):
        process = self.make_process(cmd="")

        self.assertFalse(process.start())
        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertEqual(process.error, "Empty command")

    def test_invalid_quotes(self):
        process = self.make_process(cmd='echo "hello')

        self.assertFalse(process.start())
        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertIsNotNone(process.error)

    def test_invalid_workingdir(self):
        process = self.make_process(
            workingdir=str(self.directory / "missing"),
        )

        self.assertFalse(process.start())
        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertIsNotNone(process.error)

    # Output redirections

    def test_stdout_redirection(self):
        output = self.directory / "stdout.log"

        process = self.make_process(
            cmd=self.python_command("print('hello stdout')"),
            stdout=str(output),
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)
        self.assertEqual(output.read_text(), "hello stdout\n")

    def test_stderr_redirection(self):
        output = self.directory / "stderr.log"

        process = self.make_process(
            cmd=self.python_command(
                "import sys; print('hello stderr', file=sys.stderr)"
            ),
            stderr=str(output),
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)
        self.assertEqual(output.read_text(), "hello stderr\n")

    def test_output_append(self):
        output = self.directory / "append.log"
        output.write_text("existing content\n")

        process = self.make_process(
            cmd=self.python_command("print('new content')"),
            stdout=str(output),
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)

        self.assertEqual(
            output.read_text(),
            "existing content\nnew content\n",
        )

    def test_invalid_output_path(self):
        process = self.make_process(
            stdout=str(self.directory / "missing" / "output.log"),
        )

        self.assertFalse(process.start())
        self.assertEqual(process.state, ProcessState.BACKOFF)
        self.assertIsNotNone(process.error)

    def test_discard_output(self):
        process = self.make_process(
            cmd=self.python_command(
                "import sys; "
                "sys.stdout.write('x' * 1000000); "
                "sys.stderr.write('y' * 1000000)"
            ),
            stdout=None,
            stderr=None,
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)

    # Child environment

    def test_environment(self):
        output = self.directory / "env.log"

        process = self.make_process(
            cmd=self.python_command(
                "import os; print(os.environ['TASKMASTER_TEST'])"
            ),
            env={"TASKMASTER_TEST": "42"},
            stdout=str(output),
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)
        self.assertEqual(output.read_text(), "42\n")

    def test_workingdir(self):
        output = self.directory / "cwd.log"

        process = self.make_process(
            cmd=self.python_command(
                "import os; print(os.getcwd())"
            ),
            workingdir=str(self.directory),
            stdout=str(output),
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)

        self.assertEqual(
            output.read_text().strip(),
            str(self.directory),
        )

    def test_umask(self):
        output = self.directory / "created.txt"

        process = self.make_process(
            cmd=self.python_command(
                "with open('created.txt', 'w') as f: "
                "f.write('test')"
            ),
            workingdir=str(self.directory),
            umask=0o077,
            starttime=0,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)

        permissions = stat.S_IMODE(output.stat().st_mode)

        self.assertEqual(permissions, 0o600)

    # Process states

    def test_early_exit(self):
        process = self.make_process(
            cmd="/bin/true",
            starttime=10,
        )

        self.assertTrue(process.start())
        self.assertEqual(self.wait_for_exit(process), 0)
        self.assertEqual(process.state, ProcessState.BACKOFF)

    def test_zero_starttime(self):
        process = self.make_process(starttime=0)

        self.assertTrue(process.start())
        self.assertEqual(process.state, ProcessState.RUNNING)


    # Lifecycle helpers

    def wait_for_state(self, process, state, timeout=5):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            process.update()

            if process.state is state:
                return

            time.sleep(0.01)

        self.fail(
            f"Expected state {state.name}, "
            f"got {process.state.name}"
        )

    def wait_for_file(self, path, timeout=5):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            if path.exists():
                return

            time.sleep(0.01)

        self.fail(f"File was not created: {path}")

    def make_signal_process(self, handler, **kwargs):
        ready = self.directory / "ready"

        code = (
            "import signal, time\n"
            "from pathlib import Path\n"
            f"{handler}\n"
            f"Path({str(ready)!r}).touch()\n"
            "while True:\n"
            "    time.sleep(0.1)\n"
        )

        process = self.make_process(
            cmd=self.python_command(code),
            **kwargs,
        )

        self.assertTrue(process.start())
        self.wait_for_file(ready)

        return process

    # Starting and running states

    def test_starting_before_deadline(self):
        process = self.make_process(starttime=10)

        self.assertTrue(process.start())

        process.update()

        self.assertEqual(
            process.state, ProcessState.STARTING
        )

    def test_starting_to_running(self):
        process = self.make_process(starttime=1)

        self.assertTrue(process.start())

        self.wait_for_state(
            process, ProcessState.RUNNING
        )

        self.assertIsNotNone(process.pid)

    def test_exit_after_running(self):
        process = self.make_process(
            cmd="/bin/sleep 2",
            starttime=1,
        )

        self.assertTrue(process.start())

        self.wait_for_state(
            process, ProcessState.RUNNING
        )

        self.wait_for_state(
            process, ProcessState.EXITED
        )

        self.assertEqual(process.exit_code, 0)
        self.assertIsNone(process.pid)

    def test_external_kill(self):
        process = self.make_process(starttime=0)

        self.assertTrue(process.start())

        os.kill(process.pid, signal.SIGKILL)

        self.wait_for_state(
            process, ProcessState.EXITED
        )

        self.assertEqual(
            process.exit_code, -signal.SIGKILL
        )

    # Graceful stop

    def test_stop_inactive(self):
        process = self.make_process()

        self.assertFalse(process.stop())
        self.assertEqual(
            process.state, ProcessState.STOPPED
        )

    def test_stop_running(self):
        process = self.make_process(starttime=0)

        self.assertTrue(process.start())
        self.assertTrue(process.stop())

        self.assertEqual(
            process.state, ProcessState.STOPPING
        )
        self.assertIsNotNone(process.stop_time)

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

        self.assertEqual(
            process.exit_code, -signal.SIGTERM
        )
        self.assertFalse(process.kill_sent)
        self.assertIsNone(process.pid)

    def test_stop_starting(self):
        process = self.make_process(starttime=10)

        self.assertTrue(process.start())
        self.assertEqual(
            process.state, ProcessState.STARTING
        )

        self.assertTrue(process.stop())

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

    def test_stop_twice(self):
        process = self.make_signal_process(
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
            starttime=0,
        )

        self.assertTrue(process.stop())

        stop_time = process.stop_time

        self.assertFalse(process.stop())
        self.assertEqual(process.stop_time, stop_time)

    def test_custom_stopsignal(self):
        process = self.make_process(
            starttime=0,
            stopsignal="SIGUSR1",
        )

        self.assertTrue(process.start())
        self.assertTrue(process.stop())

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

        self.assertEqual(
            process.exit_code, -signal.SIGUSR1
        )

    def test_graceful_stop(self):
        process = self.make_signal_process(
            "signal.signal(signal.SIGTERM, "
            "lambda *args: exit(0))",
            starttime=0,
            stoptime=5,
        )

        self.assertTrue(process.stop())

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

        self.assertEqual(process.exit_code, 0)
        self.assertFalse(process.kill_sent)

    # Forced stop

    def test_force_stop(self):
        process = self.make_signal_process(
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
            starttime=0,
            stoptime=1,
        )

        self.assertTrue(process.stop())

        process.update()

        self.assertEqual(
            process.state, ProcessState.STOPPING
        )
        self.assertFalse(process.kill_sent)

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

        self.assertTrue(process.kill_sent)
        self.assertEqual(
            process.exit_code, -signal.SIGKILL
        )
        self.assertGreaterEqual(
            time.monotonic() - process.stop_time, 1
        )

    def test_zero_stoptime(self):
        process = self.make_signal_process(
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
            starttime=0,
            stoptime=0,
        )

        self.assertTrue(process.stop())

        process.update()

        self.assertTrue(process.kill_sent)

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

        self.assertEqual(
            process.exit_code, -signal.SIGKILL
        )

    def test_kill_sent_once(self):
        process = self.make_signal_process(
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)",
            starttime=0,
            stoptime=0,
        )

        self.assertTrue(process.stop())

        pid = process.pid

        with patch("process.os.killpg") as killpg:
            for _ in range(5):
                process.update()

            killpg.assert_called_once_with(
                pid, signal.SIGKILL
            )

        self.assertTrue(process.kill_sent)

    # Cleanup

    def test_cleanup_running(self):
        process = self.make_process(starttime=0)

        self.assertTrue(process.start())

        process.cleanup()

        self.assertIsNone(process.process)
        self.assertIsNone(process.pid)
        self.assertEqual(
            process.state, ProcessState.STOPPED
        )
        self.assertEqual(
            process.exit_code, -signal.SIGKILL
        )

    def test_cleanup_inactive(self):
        process = self.make_process()

        process.cleanup()
        process.cleanup()

        self.assertIsNone(process.process)
        self.assertEqual(
            process.state, ProcessState.STOPPED
        )

    def test_restart_after_stop(self):
        process = self.make_process(
            starttime=0,
            stoptime=1,
        )

        self.assertTrue(process.start())
        self.assertTrue(process.stop())

        self.wait_for_state(
            process, ProcessState.STOPPED
        )

        self.assertTrue(process.start())

        self.assertEqual(
            process.state, ProcessState.RUNNING
        )
        self.assertIsNone(process.stop_time)
        self.assertIsNone(process.exit_code)
        self.assertIsNone(process.error)
        self.assertFalse(process.kill_sent)
        self.assertIsNotNone(process.pid)


if __name__ == "__main__":
    unittest.main()
