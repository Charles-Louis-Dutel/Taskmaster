import signal
import unittest

from src.signal import ShutdownRequested, SignalState, handle_sighup, handle_sigterm


class TestSignalHandlers(unittest.TestCase):

    def setUp(self):
        self.state = SignalState()

    def test_initial_state(self):
        self.assertFalse(self.state.reload_requested)
        self.assertFalse(self.state.shutdown_requested)
        self.assertFalse(self.state.shell_active)
        self.assertFalse(self.state.command_running)
        self.assertIsNone(self.state.monitor_error)

    def test_sighup_requests_reload(self):
        handle_sighup(self.state, signal.SIGHUP, None)

        self.assertTrue(self.state.reload_requested)
        self.assertFalse(self.state.shutdown_requested)

    def test_multiple_sighup_requests(self):
        for _ in range(10):
            handle_sighup(self.state, signal.SIGHUP, None)

        self.assertTrue(self.state.reload_requested)

    def test_sigterm_when_shell_inactive(self):
        handle_sigterm(self.state, signal.SIGTERM, None)

        self.assertTrue(self.state.shutdown_requested)

    def test_sigterm_interrupts_idle_shell(self):
        self.state.shell_active = True

        with self.assertRaises(ShutdownRequested):
            handle_sigterm(
                self.state, signal.SIGTERM, None
            )

        self.assertTrue(self.state.shutdown_requested)

    def test_sigterm_does_not_interrupt_command(self):
        self.state.shell_active = True
        self.state.command_running = True

        handle_sigterm(self.state, signal.SIGTERM, None)

        self.assertTrue(self.state.shutdown_requested)
        self.assertTrue(self.state.command_running)

    def test_sigterm_does_not_request_reload(self):
        handle_sigterm(self.state, signal.SIGTERM, None)

        self.assertFalse(self.state.reload_requested)

    def test_sighup_during_command(self):
        self.state.shell_active = True
        self.state.command_running = True

        handle_sighup(self.state, signal.SIGHUP, None)

        self.assertTrue(self.state.reload_requested)
        self.assertTrue(self.state.command_running)
        self.assertFalse(self.state.shutdown_requested)


if __name__ == "__main__":
    unittest.main()