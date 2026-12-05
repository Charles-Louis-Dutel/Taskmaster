
import unittest

from unittest.mock import patch, Mock

from src.main import main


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


if __name__ == "__main__":
    unittest.main()
