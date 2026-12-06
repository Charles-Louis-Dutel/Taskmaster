import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


class TestTaskmasterIntegration(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

        self.path = Path(self.directory.name) / "config.yaml"
        self.child_pids = set()

        self.write_config(numprocs=1)

        self.output = tempfile.TemporaryFile(mode="w+t")
        self.addCleanup(self.output.close)

        self.taskmaster = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-m",
                "src.main",
                str(self.path),
            ],
            stdin=subprocess.PIPE,
            stdout=self.output,
            stderr=self.output,
            text=True,
            start_new_session=True,
        )

        self.addCleanup(self.cleanup_taskmaster)

        self.wait_until(
            lambda: "taskmaster> " in self.read_output()
            and len(self.get_children()) == 1
        )

    def write_config(self, numprocs=1, cmd="/bin/sleep 600"):
        self.path.write_text(
            "programs:\n"
            "  worker:\n"
            f"    cmd: '{cmd}'\n"
            f"    numprocs: {numprocs}\n"
            "    autostart: true\n"
            "    autorestart: never\n"
            "    starttime: 0\n"
            "    stoptime: 1\n"
        )

    def read_output(self):
        with open(
            f"/proc/self/fd/{self.output.fileno()}",
            "r",
        ) as file:
            return file.read()

    def get_children(self):
        result = subprocess.run(
            [
                "ps",
                "--ppid",
                str(self.taskmaster.pid),
                "-o",
                "pid=",
            ],
            capture_output=True,
            text=True,
        )

        children = {
            int(pid)
            for pid in result.stdout.split()
        }

        self.child_pids.update(children)

        return children

    def wait_until(self, condition, timeout=5):
        deadline = time.monotonic() + timeout

        while time.monotonic() < deadline:
            if condition():
                return

            time.sleep(0.05)

        self.fail(
            "Condition not reached before timeout.\n"
            f"Taskmaster output:\n{self.read_output()}"
        )

    def pid_exists(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False

        return True

    def cleanup_taskmaster(self):
        if self.taskmaster.poll() is None:
            self.taskmaster.terminate()

            try:
                self.taskmaster.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.taskmaster.kill()
                self.taskmaster.wait(timeout=5)

        for pid in self.child_pids:
            if self.pid_exists(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

        if self.taskmaster.stdin is not None:
            self.taskmaster.stdin.close()

    def test_sighup_preserves_unchanged_process(self):
        old_children = self.get_children()

        self.taskmaster.send_signal(signal.SIGHUP)

        self.wait_until(
            lambda: "successfully (SIGHUP)"
            in self.read_output()
        )

        self.assertEqual(
            self.get_children(),
            old_children,
        )

        self.assertIsNone(self.taskmaster.poll())

    def test_sighup_increases_numprocs(self):
        old_children = self.get_children()

        self.write_config(numprocs=3)

        self.taskmaster.send_signal(signal.SIGHUP)

        self.wait_until(
            lambda: len(self.get_children()) == 3
        )

        self.assertTrue(
            old_children.issubset(self.get_children())
        )

    def test_sighup_decreases_numprocs(self):
        old_pid = next(iter(self.get_children()))

        self.write_config(numprocs=3)
        self.taskmaster.send_signal(signal.SIGHUP)

        self.wait_until(
            lambda: len(self.get_children()) == 3
        )

        self.write_config(numprocs=1)
        self.taskmaster.send_signal(signal.SIGHUP)

        self.wait_until(
            lambda: len(self.get_children()) == 1
        )

        self.assertEqual(
            self.get_children(),
            {old_pid},
        )

    def test_sighup_replaces_modified_program(self):
        old_children = self.get_children()

        self.write_config(cmd="/bin/sleep 900")

        self.taskmaster.send_signal(signal.SIGHUP)

        def replacement_started():
            children = self.get_children()

            return (
                len(children) == 1
                and children.isdisjoint(old_children)
            )

        self.wait_until(replacement_started)

        for pid in old_children:
            self.assertFalse(self.pid_exists(pid))

    def test_invalid_reload_preserves_process(self):
        old_children = self.get_children()

        self.path.write_text("programs: [")

        self.taskmaster.send_signal(signal.SIGHUP)

        self.wait_until(
            lambda: "Error:" in self.read_output()
        )

        self.assertEqual(
            self.get_children(),
            old_children,
        )

        self.assertIsNone(self.taskmaster.poll())

    def test_sigterm_stops_shell_and_children(self):
        children = self.get_children()

        self.taskmaster.send_signal(signal.SIGTERM)

        result = self.taskmaster.wait(timeout=5)

        self.assertEqual(result, 0)

        for pid in children:
            self.assertFalse(self.pid_exists(pid))

    def test_exit_command_stops_children(self):
        children = self.get_children()

        self.taskmaster.stdin.write("exit\n")
        self.taskmaster.stdin.flush()

        result = self.taskmaster.wait(timeout=5)

        self.assertEqual(result, 0)

        for pid in children:
            self.assertFalse(self.pid_exists(pid))


if __name__ == "__main__":
    unittest.main()