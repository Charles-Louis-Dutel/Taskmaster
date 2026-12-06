import tempfile
import unittest
from pathlib import Path
from threading import Lock
from unittest.mock import ANY, Mock, patch
from functools import partial
from os.path import abspath

from src.config import ConfigError, load_config
from src.main import main, reload_config
from src.supervisor import Supervisor


class TestMain(unittest.TestCase):

    def setUp(self):
        patches = {
            "load_config": patch("src.main.load_config"),
            "Supervisor": patch("src.main.Supervisor"),
            "TaskmasterShell": patch("src.main.TaskmasterShell"),
            "Thread": patch("src.main.Thread"),
            "Event": patch("src.main.Event"),
            "Lock": patch("src.main.Lock"),
        }

        for name, patcher in patches.items():
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

        self.argv = patch(
            "sys.argv",
            ["taskmaster", "config/example.yaml"],
        )
        self.argv.start()
        self.addCleanup(self.argv.stop)

        self.supervisor = self.Supervisor.return_value
        self.shell = self.TaskmasterShell.return_value
        self.thread = self.Thread.return_value
        self.event = self.Event.return_value
        self.lock = self.Lock.return_value

        self.thread.is_alive.return_value = True

    def test_main_starts_supervisor(self):
        result = main()

        self.supervisor.start_all.assert_called_once()
        self.assertEqual(result, 0)

    def test_main_starts_monitor(self):
        main()

        self.thread.start.assert_called_once()

    def test_main_starts_shell(self):
        main()

        self.shell.cmdloop.assert_called_once()

    def test_shell_receives_shared_lock(self):
        main()

        self.TaskmasterShell.assert_called_once_with(
            self.supervisor,
            self.lock,
            ANY,
        )

    def test_monitor_receives_shared_objects(self):
        main()

        self.assertEqual(
            self.Thread.call_args.kwargs["args"],
            (self.supervisor, self.lock, self.event),
        )

    def test_main_cleans_up_on_exit(self):
        main()

        self.event.set.assert_called_once()
        self.thread.join.assert_called_once()
        self.supervisor.shutdown.assert_called_once()

    def test_main_cleans_up_on_keyboard_interrupt(self):
        self.shell.cmdloop.side_effect = KeyboardInterrupt

        result = main()

        self.event.set.assert_called_once()
        self.thread.join.assert_called_once()
        self.supervisor.shutdown.assert_called_once()
        self.assertEqual(result, 0)

    def test_shutdown_order(self):
        calls = Mock()

        calls.attach_mock(self.event.set, "set")
        calls.attach_mock(self.thread.join, "join")
        calls.attach_mock(
            self.supervisor.shutdown, "shutdown"
        )

        main()

        names = [
            call[0] for call in calls.mock_calls
        ]

        self.assertEqual(
            names,
            ["set", "join", "shutdown"],
        )

    def test_startup_order(self):
        calls = Mock()

        calls.attach_mock(
            self.supervisor.start_all, "start_all"
        )
        calls.attach_mock(self.thread.start, "start")
        calls.attach_mock(self.shell.cmdloop, "cmdloop")

        main()

        names = [
            call[0] for call in calls.mock_calls
        ]

        self.assertEqual(
            names,
            ["start_all", "start", "cmdloop"],
        )

    def test_no_join_if_thread_never_started(self):
        self.supervisor.start_all.side_effect = RuntimeError
        self.thread.is_alive.return_value = False

        with self.assertRaises(RuntimeError):
            main()

        self.thread.start.assert_not_called()
        self.thread.join.assert_not_called()
        self.supervisor.shutdown.assert_called_once()

    def test_shell_receives_reload_callback(self):
        main()

        callback = self.TaskmasterShell.call_args.args[2]

        self.assertIsInstance(callback, partial)
        self.assertIs(callback.func, reload_config)

        self.assertEqual(
            callback.args,
            (
                self.Supervisor.return_value,
                self.Lock.return_value,
                abspath("config/example.yaml"),
            ),
        )


class TestReloadConfig(unittest.TestCase):
    def setUp(self) -> None:
        self.supervisor = Mock()
        self.lock = Lock()
        self.config_path = "/tmp/taskmaster.yaml"

    def test_reload_loads_correct_path(self):
        with patch("src.main.load_config") as load:
            reload_config(
                self.supervisor,
                self.lock,
                self.config_path,
            )

            load.assert_called_once_with(self.config_path)

            self.supervisor.apply_config.assert_called_once_with(
                load.return_value
            )

    def test_reload_loads_config_without_lock(self):
        def load(path):
            self.assertFalse(self.lock.locked())
            return Mock()

        with patch("src.main.load_config", side_effect=load):
            reload_config(
                self.supervisor,
                self.lock,
                self.config_path,
            )

    def test_reload_applies_config_with_lock(self):
        def apply(config):
            self.assertTrue(self.lock.locked())

        self.supervisor.apply_config.side_effect = apply

        with patch("src.main.load_config"):
            reload_config(
                self.supervisor,
                self.lock,
                self.config_path,
            )

        self.assertFalse(self.lock.locked())

    def test_invalid_config_is_not_applied(self):
        with patch(
            "src.main.load_config",
            side_effect=ConfigError("Invalid configuration"),
        ):
            with self.assertRaises(ConfigError):
                reload_config(
                    self.supervisor,
                    self.lock,
                    self.config_path,
                )

        self.supervisor.apply_config.assert_not_called()
        self.assertFalse(self.lock.locked())

    def test_lock_released_after_apply_error(self):
        self.supervisor.apply_config.side_effect = RuntimeError(
            "Unexpected failure"
        )

        with patch("src.main.load_config"):
            with self.assertRaises(RuntimeError):
                reload_config(
                    self.supervisor,
                    self.lock,
                    self.config_path,
                )

        self.assertFalse(self.lock.locked())

    def test_reload_real_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"

            path.write_text(
                "programs:\n"
                "  worker:\n"
                "    cmd: '/bin/sleep 600'\n"
                "    autostart: false\n"
            )

            supervisor = Supervisor(load_config(str(path)))
            self.addCleanup(supervisor.shutdown)

            old_process = supervisor.processes["worker"][0]

            path.write_text(
                "programs:\n"
                "  worker:\n"
                "    cmd: '/bin/sleep 600'\n"
                "    autostart: false\n"
                "    numprocs: 2\n"
            )

            reload_config(supervisor, self.lock, str(path))

            self.assertEqual(
                len(supervisor.processes["worker"]), 2
            )

            self.assertIs(
                supervisor.processes["worker"][0],
                old_process,
            )

    def test_invalid_file_preserves_active_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.yaml"

            path.write_text(
                "programs:\n"
                "  worker:\n"
                "    cmd: '/bin/sleep 600'\n"
                "    autostart: false\n"
            )

            config = load_config(str(path))
            supervisor = Supervisor(config)

            self.addCleanup(supervisor.shutdown)

            process = supervisor.processes["worker"][0]
            runtime = supervisor.runtime["worker:0"]

            path.write_text("programs: [")

            with self.assertRaises(ConfigError):
                reload_config(
                    supervisor, self.lock, str(path)
                )

            self.assertIs(supervisor.config, config)
            self.assertIs(
                supervisor.processes["worker"][0], process
            )
            self.assertIs(
                supervisor.runtime["worker:0"], runtime
            )

    def test_missing_file_preserves_active_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.yaml"

            with self.assertRaises(ConfigError):
                reload_config(
                    self.supervisor, self.lock, str(path)
                )

            self.supervisor.apply_config.assert_not_called()

if __name__ == "__main__":
    unittest.main()
