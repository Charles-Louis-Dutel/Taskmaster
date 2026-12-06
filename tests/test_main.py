import io
import os
import signal
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from functools import partial
from os.path import abspath
from pathlib import Path
from threading import Event, Lock, Thread
from unittest.mock import ANY, Mock, patch

from src.config import ConfigError, load_config
from src.main import main, monitor_loop, reload_config
from src.signal import ShutdownRequested, SignalState, handle_sighup, handle_sigterm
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

        self.lock = Mock(name="supervisor_lock")
        self.reload_lock = Mock(name="reload_lock")

        self.Lock.side_effect = [
            self.lock,
            self.reload_lock,
        ]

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
            ANY,
        )

    def test_monitor_receives_shared_objects(self):
        main()

        self.assertEqual(
            self.Thread.call_args.kwargs["args"],
            (self.supervisor, self.lock, self.event),
        )

        shell_args = self.TaskmasterShell.call_args.args
        monitor_kwargs = self.Thread.call_args.kwargs["kwargs"]

        self.assertIs(
            monitor_kwargs["reload_callback"],
            shell_args[2],
        )

        self.assertIs(
            monitor_kwargs["signal_state"],
            shell_args[3],
        )

        self.assertIsInstance(
            monitor_kwargs["signal_state"],
            SignalState,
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
                self.supervisor,
                self.lock,
                abspath("config/example.yaml"),
                self.reload_lock,
            ),
        )

        self.assertEqual(self.Lock.call_count, 2)
        self.assertIsNot(self.lock, self.reload_lock)

    def test_signal_handlers_installed(self):
        def check_handlers():
            state = self.TaskmasterShell.call_args.args[3]

            sighup = signal.getsignal(signal.SIGHUP)
            sigterm = signal.getsignal(signal.SIGTERM)

            self.assertIsInstance(sighup, partial)
            self.assertIsInstance(sigterm, partial)

            self.assertIs(sighup.func, handle_sighup)
            self.assertIs(sigterm.func, handle_sigterm)

            self.assertEqual(sighup.args, (state,))
            self.assertEqual(sigterm.args, (state,))

        self.shell.cmdloop.side_effect = check_handlers

        main()

    def test_signal_handlers_restored_on_exit(self):
        old_sighup = signal.getsignal(signal.SIGHUP)
        old_sigterm = signal.getsignal(signal.SIGTERM)

        main()

        self.assertIs(
            signal.getsignal(signal.SIGHUP),
            old_sighup,
        )
        self.assertIs(
            signal.getsignal(signal.SIGTERM),
            old_sigterm,
        )

    def test_signal_handlers_restored_on_error(self):
        old_sighup = signal.getsignal(signal.SIGHUP)
        old_sigterm = signal.getsignal(signal.SIGTERM)

        self.supervisor.shutdown.side_effect = RuntimeError(
            "Shutdown failure"
        )

        with self.assertRaises(RuntimeError):
            main()

        self.assertIs(
            signal.getsignal(signal.SIGHUP),
            old_sighup,
        )
        self.assertIs(
            signal.getsignal(signal.SIGTERM),
            old_sigterm,
        )

    def test_shell_active_during_cmdloop(self):
        def check_state():
            state = self.TaskmasterShell.call_args.args[3]

            self.assertTrue(state.shell_active)

        self.shell.cmdloop.side_effect = check_state

        main()

        state = self.TaskmasterShell.call_args.args[3]

        self.assertFalse(state.shell_active)

    def test_main_cleans_up_on_shutdown_requested(self):
        self.shell.cmdloop.side_effect = ShutdownRequested

        result = main()

        self.event.set.assert_called_once()
        self.thread.join.assert_called_once()
        self.supervisor.shutdown.assert_called_once()

        self.assertEqual(result, 0)

    def test_main_returns_error_after_monitor_failure(self):
        def fail_monitor():
            state = self.TaskmasterShell.call_args.args[3]

            state.monitor_error = RuntimeError(
                "Monitor failure"
            )

            handle_sigterm(
                state,
                signal.SIGTERM,
                None,
            )

        self.shell.cmdloop.side_effect = fail_monitor

        output = io.StringIO()

        with redirect_stderr(output):
            result = main()

        self.assertEqual(result, 1)

        self.assertIn(
            "Fatal monitor error: Monitor failure",
            output.getvalue(),
        )

        self.event.set.assert_called_once()
        self.thread.join.assert_called_once()
        self.supervisor.shutdown.assert_called_once()


class TestReloadConfig(unittest.TestCase):

    def setUp(self) -> None:
        self.supervisor = Mock()
        self.lock = Lock()
        self.reload_lock = Lock()
        self.config_path = "/tmp/taskmaster.yaml"

    def test_reload_loads_correct_path(self):
        with patch("src.main.load_config") as load:
            reload_config(
                self.supervisor,
                self.lock,
                self.config_path,
                self.reload_lock,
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
                self.reload_lock,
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
                self.reload_lock,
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
                    self.reload_lock,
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
                    self.reload_lock,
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

            reload_config(
                supervisor,
                self.lock,
                str(path),
                self.reload_lock,
            )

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
                    supervisor,
                    self.lock,
                    str(path),
                    self.reload_lock,
                )

            self.assertIs(supervisor.config, config)

            self.assertIs(
                supervisor.processes["worker"][0],
                process,
            )

            self.assertIs(
                supervisor.runtime["worker:0"],
                runtime,
            )

    def test_missing_file_preserves_active_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "missing.yaml"

            with self.assertRaises(ConfigError):
                reload_config(
                    self.supervisor,
                    self.lock,
                    str(path),
                    self.reload_lock,
                )

            self.supervisor.apply_config.assert_not_called()

    def test_reload_lock_held_during_loading(self):
        def load(path):
            self.assertTrue(self.reload_lock.locked())
            self.assertFalse(self.lock.locked())
            return Mock()

        with patch("src.main.load_config", side_effect=load):
            reload_config(
                self.supervisor,
                self.lock,
                self.config_path,
                self.reload_lock,
            )

        self.assertFalse(self.reload_lock.locked())

    def test_both_locks_held_during_apply(self):
        def apply(config):
            self.assertTrue(self.reload_lock.locked())
            self.assertTrue(self.lock.locked())

        self.supervisor.apply_config.side_effect = apply

        with patch("src.main.load_config"):
            reload_config(
                self.supervisor,
                self.lock,
                self.config_path,
                self.reload_lock,
            )

        self.assertFalse(self.reload_lock.locked())
        self.assertFalse(self.lock.locked())

    def test_reload_lock_released_after_config_error(self):
        with patch(
            "src.main.load_config",
            side_effect=ConfigError("Invalid configuration"),
        ):
            with self.assertRaises(ConfigError):
                reload_config(
                    self.supervisor,
                    self.lock,
                    self.config_path,
                    self.reload_lock,
                )

        self.assertFalse(self.reload_lock.locked())
        self.assertFalse(self.lock.locked())

    def test_reload_lock_released_after_apply_error(self):
        self.supervisor.apply_config.side_effect = RuntimeError(
            "Apply failure"
        )

        with patch("src.main.load_config"):
            with self.assertRaises(RuntimeError):
                reload_config(
                    self.supervisor,
                    self.lock,
                    self.config_path,
                    self.reload_lock,
                )

        self.assertFalse(self.reload_lock.locked())
        self.assertFalse(self.lock.locked())

    def test_concurrent_reloads_are_serialized(self):
        first_loading = Event()
        release_first = Event()
        second_started = Event()
        second_loading = Event()

        config_a = Mock()
        config_b = Mock()

        errors = []

        def load(path):
            if path == "first.yaml":
                first_loading.set()

                if not release_first.wait(5):
                    raise TimeoutError("First reload blocked")

                return config_a

            second_loading.set()
            return config_b

        def run_reload(path):
            try:
                if path == "second.yaml":
                    second_started.set()

                reload_config(
                    self.supervisor,
                    self.lock,
                    path,
                    self.reload_lock,
                )
            except Exception as error:
                errors.append(error)

        first = Thread(
            target=run_reload,
            args=("first.yaml",),
            daemon=True,
        )

        second = Thread(
            target=run_reload,
            args=("second.yaml",),
            daemon=True,
        )

        with patch("src.main.load_config", side_effect=load):
            try:
                first.start()
                self.assertTrue(first_loading.wait(2))

                second.start()
                self.assertTrue(second_started.wait(2))

                self.assertFalse(second_loading.wait(0.1))
            finally:
                release_first.set()

                if first.ident is not None:
                    first.join(timeout=5)

                if second.ident is not None:
                    second.join(timeout=5)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])

        applied = [
            call.args[0]
            for call in self.supervisor.apply_config.call_args_list
        ]

        self.assertEqual(applied, [config_a, config_b])


class TestMonitorSignalHandling(unittest.TestCase):

    def setUp(self):
        self.supervisor = Mock()
        self.lock = Lock()
        self.stop_event = Event()
        self.state = SignalState()
        self.callback = Mock()

        self.supervisor.update.side_effect = (
            self.stop_event.set
        )

        kill_patcher = patch("src.main.os.kill")
        self.kill = kill_patcher.start()
        self.addCleanup(kill_patcher.stop)

    def run_monitor(self, expect_error=False):
        with redirect_stdout(io.StringIO()):
            with redirect_stderr(io.StringIO()):
                monitor_loop(
                    self.supervisor,
                    self.lock,
                    self.stop_event,
                    interval=0,
                    signal_state=self.state,
                    reload_callback=self.callback,
                )

        if not expect_error:
            self.assertIsNone(self.state.monitor_error)
            self.kill.assert_not_called()

    def test_no_reload_without_request(self):
        self.run_monitor()

        self.callback.assert_not_called()
        self.supervisor.update.assert_called_once()

    def test_reload_requested(self):
        self.state.reload_requested = True

        self.run_monitor()

        self.callback.assert_called_once_with()
        self.assertFalse(self.state.reload_requested)
        self.supervisor.update.assert_called_once()

    def test_reload_callback_called_without_supervisor_lock(self):
        self.state.reload_requested = True

        def reload():
            self.assertFalse(self.lock.locked())

        self.callback.side_effect = reload

        self.run_monitor()

        self.callback.assert_called_once()

    def test_reload_flag_reset_before_callback(self):
        self.state.reload_requested = True

        def reload():
            self.assertFalse(self.state.reload_requested)

        self.callback.side_effect = reload

        self.run_monitor()

        self.callback.assert_called_once()

    def test_invalid_reload_keeps_monitor_running(self):
        self.state.reload_requested = True

        self.callback.side_effect = ConfigError(
            "Invalid configuration"
        )

        self.run_monitor()

        self.supervisor.update.assert_called_once()
        self.assertIsNone(self.state.monitor_error)
        self.assertFalse(self.state.reload_requested)

    def test_sighup_during_reload_is_preserved(self):
        self.state.reload_requested = True

        def reload():
            handle_sighup(
                self.state,
                signal.SIGHUP,
                None,
            )

        self.callback.side_effect = reload

        self.run_monitor()

        self.callback.assert_called_once()
        self.assertTrue(self.state.reload_requested)

    def test_second_reload_request_processed(self):
        self.state.reload_requested = True

        def reload():
            if self.callback.call_count == 1:
                self.state.reload_requested = True

        def update():
            if self.supervisor.update.call_count == 2:
                self.stop_event.set()

        self.callback.side_effect = reload
        self.supervisor.update.side_effect = update

        self.run_monitor()

        self.assertEqual(self.callback.call_count, 2)
        self.assertFalse(self.state.reload_requested)

    def test_monitor_error_requests_shutdown(self):
        error = RuntimeError("Monitor failure")
        self.supervisor.update.side_effect = error

        self.run_monitor(expect_error=True)

        self.assertIs(self.state.monitor_error, error)
        self.assertTrue(self.stop_event.is_set())

        self.kill.assert_called_once_with(
            os.getpid(),
            signal.SIGTERM,
        )

    def test_monitor_releases_lock_after_error(self):
        self.supervisor.update.side_effect = RuntimeError(
            "Monitor failure"
        )

        self.run_monitor(expect_error=True)

        self.assertFalse(self.lock.locked())
        self.assertIsNotNone(self.state.monitor_error)

    def test_unexpected_reload_error_is_fatal(self):
        self.state.reload_requested = True

        error = RuntimeError("Reload failure")
        self.callback.side_effect = error

        self.run_monitor(expect_error=True)

        self.assertIs(self.state.monitor_error, error)
        self.assertTrue(self.stop_event.is_set())
        self.supervisor.update.assert_not_called()

        self.kill.assert_called_once_with(
            os.getpid(),
            signal.SIGTERM,
        )

    def test_monitor_error_without_signal_state_propagates(self):
        self.supervisor.update.side_effect = RuntimeError(
            "Monitor failure"
        )

        with self.assertRaises(RuntimeError):
            monitor_loop(
                self.supervisor,
                self.lock,
                self.stop_event,
                interval=0,
            )

        self.kill.assert_not_called()

    def test_monitor_already_stopped(self):
        self.stop_event.set()
        self.state.reload_requested = True

        self.run_monitor()

        self.callback.assert_not_called()
        self.supervisor.update.assert_not_called()


if __name__ == "__main__":
    unittest.main()