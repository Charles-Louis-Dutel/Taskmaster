
import unittest

from threading import Thread, Event, Lock
from unittest.mock import Mock

from src.main import monitor_loop


class TestMonitorLoop(unittest.TestCase):

    def setUp(self):
        self.supervisor = Mock()
        self.lock = Lock()
        self.stop_event = Event()

    def start_monitor(self, interval=0.01):
        thread = Thread(
            target=monitor_loop,
            args=(
                self.supervisor,
                self.lock,
                self.stop_event,
                interval,
            ),
            daemon=True,
        )
        self.addCleanup(self.stop_monitor, thread)
        thread.start()
        return thread

    def stop_monitor(self, thread):
        self.stop_event.set()
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())

    def test_monitor_calls_update(self):
        updated = Event()
        self.supervisor.update.side_effect = updated.set

        self.start_monitor()

        self.assertTrue(updated.wait(timeout=2))
        self.supervisor.update.assert_called()

    def test_monitor_updates_repeatedly(self):
        updated = Event()

        def update():
            if self.supervisor.update.call_count >= 3:
                updated.set()

        self.supervisor.update.side_effect = update

        self.start_monitor()

        self.assertTrue(updated.wait(timeout=2))
        self.assertGreaterEqual(
            self.supervisor.update.call_count, 3
        )

    def test_monitor_stops_on_event(self):
        updated = Event()
        self.supervisor.update.side_effect = updated.set

        thread = self.start_monitor(interval=10)

        self.assertTrue(updated.wait(timeout=2))

        self.stop_event.set()
        thread.join(timeout=2)

        self.assertFalse(thread.is_alive())

    def test_monitor_does_not_start_if_event_is_set(self):
        self.stop_event.set()

        thread = self.start_monitor()
        thread.join(timeout=2)

        self.assertFalse(thread.is_alive())
        self.supervisor.update.assert_not_called()

    def test_monitor_holds_lock_during_update(self):
        updated = Event()
        lock_states = []

        def update():
            lock_states.append(self.lock.locked())
            updated.set()

        self.supervisor.update.side_effect = update

        self.start_monitor()

        self.assertTrue(updated.wait(timeout=2))
        self.assertTrue(all(lock_states))

    def test_monitor_releases_lock_after_update(self):
        updated = Event()
        self.supervisor.update.side_effect = updated.set

        self.start_monitor(interval=10)

        self.assertTrue(updated.wait(timeout=2))

        acquired = self.lock.acquire(timeout=2)

        if acquired:
            self.lock.release()

        self.assertTrue(acquired)


if __name__ == "__main__":
    unittest.main()
