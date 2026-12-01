
import tempfile
import unittest
from pathlib import Path

import yaml

from src.config import (
    ConfigError,
    ProgramConfig,
    TaskmasterConfig,
    load_config,
)


class TestConfig(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.config_path = Path(self.temp_dir.name) / "config.yaml"

    def load_yaml(self, content: str) -> TaskmasterConfig:
        self.config_path.write_text(content, encoding="utf-8")
        return load_config(str(self.config_path))

    def load_program(self, **parameters) -> ProgramConfig:
        data = {
            "programs": {
                "test": {
                    "cmd": "/bin/sleep 60",
                    **parameters,
                }
            }
        }
        config = self.load_yaml(yaml.safe_dump(data))
        return config.programs["test"]

    # Valid configurations

    def test_valid_config(self):
        config = load_config("config/example.yaml")

        self.assertIsInstance(config, TaskmasterConfig)
        self.assertEqual(len(config.programs), 2)
        self.assertIn("sleeper", config.programs)
        self.assertIn("worker", config.programs)
        self.assertIsInstance(
            config.programs["sleeper"], ProgramConfig
        )

    def test_normalized_values(self):
        config = load_config("config/example.yaml")

        sleeper = config.programs["sleeper"]
        worker = config.programs["worker"]

        self.assertEqual(sleeper.exitcodes, [0, 2])
        self.assertEqual(worker.exitcodes, [0])
        self.assertEqual(sleeper.stopsignal, "SIGTERM")
        self.assertEqual(worker.stopsignal, "SIGINT")
        self.assertEqual(sleeper.env["ANSWER"], "42")
        self.assertEqual(sleeper.umask, 0o022)
        self.assertEqual(worker.umask, 0o077)

    def test_default_values(self):
        program = self.load_program()

        self.assertEqual(program.cmd, "/bin/sleep 60")
        self.assertEqual(program.numprocs, 1)
        self.assertTrue(program.autostart)
        self.assertEqual(program.autorestart, "unexpected")
        self.assertEqual(program.exitcodes, [0])
        self.assertEqual(program.starttime, 1)
        self.assertEqual(program.startretries, 3)
        self.assertEqual(program.stopsignal, "SIGTERM")
        self.assertEqual(program.stoptime, 10)
        self.assertIsNone(program.stdout)
        self.assertIsNone(program.stderr)
        self.assertEqual(program.env, {})
        self.assertEqual(program.workingdir, "/")
        self.assertEqual(program.umask, 0o022)

    def test_empty_programs(self):
        config = self.load_yaml("programs: {}")
        self.assertEqual(config.programs, {})

    def test_default_containers_are_independent(self):
        first = self.load_program()
        second = self.load_program()

        self.assertIsNot(first.env, second.env)
        self.assertIsNot(first.exitcodes, second.exitcodes)

    # File loading errors

    def test_missing_file(self):
        path = Path(self.temp_dir.name) / "missing.yaml"

        with self.assertRaises(ConfigError):
            load_config(str(path))

    def test_directory_instead_of_file(self):
        with self.assertRaises(ConfigError):
            load_config(self.temp_dir.name)

    def test_invalid_yaml(self):
        with self.assertRaises(ConfigError):
            self.load_yaml("programs: [1, 2")

    def test_invalid_encoding(self):
        self.config_path.write_bytes(b"\xff\xfe\xff")

        with self.assertRaises(ConfigError):
            load_config(str(self.config_path))

    # Invalid configuration structure

    def test_invalid_structure(self):
        invalid_configs = [
            "",
            "null",
            "42",
            "[]",
            "{}",
            "hello: world",
            "programs: null",
            "programs: []",
            "programs: 42",
            "programs: {42: {}}",
            'programs: {"": {}}',
            'programs: {"   ": {}}',
            "programs: {test: true}",
            "programs: {test: []}",
            "programs: {}\nunknown: true",
        ]

        for content in invalid_configs:
            with self.subTest(content=content):
                with self.assertRaises(ConfigError):
                    self.load_yaml(content)

    def test_missing_cmd(self):
        with self.assertRaises(ConfigError):
            self.load_yaml("programs: {test: {}}")

    def test_unknown_parameter(self):
        with self.assertRaises(ConfigError):
            self.load_program(numproc=3)

    # Invalid program parameters

    def test_invalid_parameters(self):
        invalid_values = {
            "cmd": [None, "", "   ", 42, []],
            "numprocs": [None, 0, -1, True, "2", 2.5],
            "autostart": [None, 0, 1, "true", []],
            "autorestart": [
                None, "", "invalid", "ALWAYS", True, []
            ],
            "exitcodes": [
                None, -1, 256, True, "0",
                [0, True], [0, "2"], [256], [[]]
            ],
            "starttime": [None, -1, True, "5", 1.5],
            "startretries": [None, -1, True, "3", 1.5],
            "stopsignal": [
                None, "", "HELLO", "KILL", "STOP", 15
            ],
            "stoptime": [None, -1, True, "10", 1.5],
            "stdout": ["", "   ", 42, True, []],
            "stderr": ["", "   ", 42, True, []],
            "env": [
                None, [], "invalid",
                {"": "value"},
                {"A=B": "value"},
                {42: "value"},
                {"VAR": None},
                {"VAR": [1, 2]},
                {"VAR": {"nested": "value"}},
                {"VAR": "a\0b"},
                {"A\0B": "value"},
            ],
            "workingdir": [None, "", "   ", 42, []],
            "umask": [None, -1, 512, True, "022", 1.5],
        }

        for key, values in invalid_values.items():
            for value in values:
                with self.subTest(parameter=key, value=value):
                    with self.assertRaises(ConfigError):
                        self.load_program(**{key: value})

    # Valid boundary values

    def test_integer_boundaries(self):
        program = self.load_program(
            numprocs=1,
            starttime=0,
            startretries=0,
            stoptime=0,
        )

        self.assertEqual(program.numprocs, 1)
        self.assertEqual(program.starttime, 0)
        self.assertEqual(program.startretries, 0)
        self.assertEqual(program.stoptime, 0)

    def test_umask_boundaries(self):
        for value in (0, 0o022, 0o077, 0o777):
            with self.subTest(value=value):
                program = self.load_program(umask=value)
                self.assertEqual(program.umask, value)

    def test_octal_yaml(self):
        config = self.load_yaml(
            "programs:\n"
            "    test:\n"
            "        cmd: /bin/sleep 60\n"
            "        umask: 077\n"
        )

        self.assertEqual(config.programs["test"].umask, 0o077)

    def test_exitcodes_normalization(self):
        cases = [
            (0, [0]),
            (255, [255]),
            ([], []),
            ([2, 0, 2], [0, 2]),
            ([255, 0], [0, 255]),
        ]

        for value, expected in cases:
            with self.subTest(value=value):
                program = self.load_program(exitcodes=value)
                self.assertEqual(program.exitcodes, expected)

    def test_stopsignal_normalization(self):
        cases = [
            ("TERM", "SIGTERM"),
            ("term", "SIGTERM"),
            ("SIGTERM", "SIGTERM"),
            ("INT", "SIGINT"),
            ("USR1", "SIGUSR1"),
            ("sigusr2", "SIGUSR2"),
            ("QUIT", "SIGQUIT"),
            ("HUP", "SIGHUP"),
        ]

        for value, expected in cases:
            with self.subTest(value=value):
                program = self.load_program(stopsignal=value)
                self.assertEqual(program.stopsignal, expected)

    def test_autorestart_policies(self):
        for policy in ("always", "never", "unexpected"):
            with self.subTest(policy=policy):
                program = self.load_program(autorestart=policy)
                self.assertEqual(program.autorestart, policy)

    def test_output_redirection(self):
        program = self.load_program(
            stdout="/tmp/test.stdout",
            stderr=None,
        )

        self.assertEqual(program.stdout, "/tmp/test.stdout")
        self.assertIsNone(program.stderr)

    def test_environment_normalization(self):
        program = self.load_program(
            env={
                "TEXT": "hello",
                "NUMBER": 42,
                "FLOAT": 2.5,
                "BOOLEAN": True,
                "EMPTY": "",
            }
        )

        self.assertEqual(
            program.env,
            {
                "TEXT": "hello",
                "NUMBER": "42",
                "FLOAT": "2.5",
                "BOOLEAN": "True",
                "EMPTY": "",
            },
        )

    # Configuration comparison for future hot-reload

    def test_identical_configurations(self):
        first = self.load_program()
        second = self.load_program()

        self.assertEqual(first, second)
        self.assertIsNot(first, second)

    def test_equivalent_configurations(self):
        first = self.load_program(
            exitcodes=[0, 2],
            stopsignal="TERM",
            env={"ANSWER": 42},
        )

        second = self.load_program(
            exitcodes=[2, 0, 2],
            stopsignal="SIGTERM",
            env={"ANSWER": "42"},
        )

        self.assertEqual(first, second)

    def test_modified_configuration(self):
        first = self.load_program(numprocs=1)
        second = self.load_program(numprocs=3)

        self.assertNotEqual(first, second)

    def test_global_configuration_comparison(self):
        first = self.load_yaml(
            "programs: {test: {cmd: '/bin/sleep 60'}}"
        )

        second = self.load_yaml(
            "programs: {test: {cmd: '/bin/sleep 60'}}"
        )

        third = self.load_yaml("programs: {}")

        self.assertEqual(first, second)
        self.assertNotEqual(first, third)

    def test_duplicate_parameter(self):
        with self.assertRaises(ConfigError):
            self.load_yaml(
                "programs:\n"
                "    test:\n"
                "        cmd: /bin/sleep 60\n"
                "        numprocs: 1\n"
                "        numprocs: 5\n"
            )

    def test_duplicate_program(self):
        with self.assertRaises(ConfigError):
            self.load_yaml(
                "programs:\n"
                "    test: {cmd: /bin/sleep 60}\n"
                "    test: {cmd: /bin/sleep 30}\n"
            )

    def test_duplicate_root_key(self):
        with self.assertRaises(ConfigError):
            self.load_yaml("programs: {}\nprograms: {}")

    def test_null_characters(self):
        for key in ("cmd", "workingdir", "stdout", "stderr"):
            with self.subTest(parameter=key):
                with self.assertRaises(ConfigError):
                    self.load_program(**{key: "abc\0def"})


if __name__ == "__main__":
    unittest.main()
