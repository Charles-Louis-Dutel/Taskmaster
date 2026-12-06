import unittest

from dataclasses import replace

from src.config import ProgramConfig, TaskmasterConfig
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


if __name__ == "__main__":
    unittest.main()