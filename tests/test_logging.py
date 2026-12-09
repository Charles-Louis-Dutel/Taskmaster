
import io
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.config import ConfigError
from src.logging_setup import close_logging, configure_logging
from src.main import main


class TestConfigureLogging(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.log_path = Path(self.temp_dir.name) / "taskmaster.log"

        self.root_logger = logging.getLogger()
        self.initial_level = self.root_logger.level

        self.handlers = []

        self.logger = logging.getLogger("src.test_logging")
        self.initial_logger_level = self.logger.level
        self.initial_propagate = self.logger.propagate

        self.logger.setLevel(logging.NOTSET)
        self.logger.propagate = True

    def tearDown(self):
        for handler in self.handlers:
            self.root_logger.removeHandler(handler)
            handler.close()

        self.root_logger.setLevel(self.initial_level)
        self.logger.setLevel(self.initial_logger_level)
        self.logger.propagate = self.initial_propagate

        self.temp_dir.cleanup()

    def configure(self, log_path=None, level=logging.INFO):
        if log_path is None:
            log_path = self.log_path

        handler = configure_logging(log_path, level)
        self.handlers.append(handler)

        return handler

    def read_logs(self):
        return self.log_path.read_text(encoding="utf-8")

    def test_creates_log_file(self):
        self.assertFalse(self.log_path.exists())

        handler = self.configure()

        self.assertTrue(self.log_path.is_file())
        self.assertIsInstance(handler, logging.FileHandler)
        self.assertIn(handler, self.root_logger.handlers)

    def test_creates_parent_directories(self):
        self.log_path = (
            Path(self.temp_dir.name)
            / "nested"
            / "logs"
            / "taskmaster.log"
        )

        self.assertFalse(self.log_path.parent.exists())

        self.configure()

        self.assertTrue(self.log_path.parent.is_dir())
        self.assertTrue(self.log_path.is_file())

    def test_child_logger_writes_to_file(self):
        self.configure()

        self.logger.info("Process started")

        logs = self.read_logs()

        self.assertIn("src.test_logging", logs)
        self.assertIn("Process started", logs)

    def test_log_format(self):
        self.configure()

        self.logger.info("Process started")

        logs = self.read_logs().strip()

        self.assertRegex(
            logs,
            r"^\d{4}-\d{2}-\d{2} "
            r"\d{2}:\d{2}:\d{2} "
            r"\| INFO {5}"
            r"\| src\.test_logging "
            r"\| Process started$"
        )

    def test_default_level_filters_debug(self):
        handler = configure_logging(self.log_path)
        self.handlers.append(handler)

        self.logger.debug("Debug message")
        self.logger.info("Info message")
        self.logger.warning("Warning message")
        self.logger.error("Error message")
        self.logger.critical("Critical message")

        logs = self.read_logs()

        self.assertNotIn("Debug message", logs)
        self.assertIn("Info message", logs)
        self.assertIn("Warning message", logs)
        self.assertIn("Error message", logs)
        self.assertIn("Critical message", logs)

    def test_debug_level(self):
        self.configure(level=logging.DEBUG)

        self.logger.debug("Debug message")

        self.assertIn("Debug message", self.read_logs())

    def test_handler_filters_child_logger(self):
        self.configure(level=logging.WARNING)

        self.logger.setLevel(logging.DEBUG)

        self.logger.debug("Debug message")
        self.logger.info("Info message")
        self.logger.warning("Warning message")

        logs = self.read_logs()

        self.assertNotIn("Debug message", logs)
        self.assertNotIn("Info message", logs)
        self.assertIn("Warning message", logs)

    def test_preserves_existing_logs(self):
        self.log_path.write_text(
            "Previous execution\n",
            encoding="utf-8",
        )

        self.configure()

        self.logger.info("New execution")

        logs = self.read_logs()

        self.assertIn("Previous execution\n", logs)
        self.assertIn("New execution", logs)
        self.assertTrue(logs.startswith("Previous execution\n"))

    def test_utf8_encoding(self):
        self.configure()

        self.logger.info("Échec du démarrage : accès refusé")

        self.assertIn(
            "Échec du démarrage : accès refusé",
            self.read_logs(),
        )

    def test_invalid_log_path_raises_oserror(self):
        self.log_path.mkdir()

        with self.assertRaises(OSError):
            self.configure()



class TestCloseLogging(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.log_path = Path(self.temp_dir.name) / "taskmaster.log"

        self.root_logger = logging.getLogger()
        self.initial_level = self.root_logger.level

        self.handler = configure_logging(
            self.log_path,
            level=logging.DEBUG,
        )

    def tearDown(self):
        self.root_logger.removeHandler(self.handler)
        self.handler.close()
        self.root_logger.setLevel(self.initial_level)
        self.temp_dir.cleanup()

    def test_handler_removed_and_closed(self):
        self.assertIn(self.handler, self.root_logger.handlers)
        self.assertIsNotNone(self.handler.stream)

        close_logging(self.handler, self.initial_level)

        self.assertNotIn(self.handler, self.root_logger.handlers)
        self.assertIsNone(self.handler.stream)

    def test_restores_previous_level(self):
        self.assertEqual(self.root_logger.level, logging.DEBUG)

        close_logging(self.handler, logging.WARNING)

        self.assertEqual(self.root_logger.level, logging.WARNING)

    def test_preserves_other_handlers(self):
        other_handler = logging.NullHandler()
        self.root_logger.addHandler(other_handler)

        try:
            close_logging(self.handler, self.initial_level)

            self.assertIn(other_handler, self.root_logger.handlers)
            self.assertNotIn(self.handler, self.root_logger.handlers)
        finally:
            self.root_logger.removeHandler(other_handler)
            other_handler.close()



class TestMainLogging(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.log_path = Path(self.temp_dir.name) / "taskmaster.log"

        self.root_logger = logging.getLogger()
        self.initial_level = self.root_logger.level
        self.initial_handlers = list(self.root_logger.handlers)

        self.root_logger.setLevel(logging.WARNING)

    def tearDown(self):
        for handler in list(self.root_logger.handlers):
            if handler not in self.initial_handlers:
                self.root_logger.removeHandler(handler)
                handler.close()

        self.root_logger.setLevel(self.initial_level)
        self.temp_dir.cleanup()

    def configure_test_logging(self):
        return configure_logging(self.log_path)

    def test_main_logs_startup_and_shutdown(self):
        with (
            patch("sys.argv", ["taskmaster", "config.yaml"]),
            patch("src.main.configure_logging",
                  side_effect=self.configure_test_logging),
            patch("src.main.load_config"),
            patch("src.main.Supervisor"),
            patch("src.main.TaskmasterShell"),
            patch("src.main.Thread") as mock_thread,
            patch("src.main.signal.signal"),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            mock_thread.return_value.is_alive.return_value = True

            result = main()

        self.assertEqual(result, 0)
        self.assertTrue(self.log_path.is_file())

        logs = self.log_path.read_text(encoding="utf-8")

        self.assertIn("Taskmaster starting", logs)
        self.assertIn("Taskmaster shutting down", logs)

        self.assertEqual(self.root_logger.level, logging.WARNING)
        self.assertEqual(self.root_logger.handlers,
                         self.initial_handlers)

    def test_logging_initialization_failure(self):
        with (
            patch("sys.argv", ["taskmaster", "config.yaml"]),
            patch("src.main.configure_logging",
                  side_effect=PermissionError("Access denied")),
            patch("src.main.load_config") as mock_load,
            patch("src.main.Supervisor") as mock_supervisor,
            patch("src.main.Thread") as mock_thread,
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            result = main()

        self.assertEqual(result, 1)
        self.assertIn("Error initializing logging", stderr.getvalue())
        self.assertIn("Access denied", stderr.getvalue())

        mock_load.assert_not_called()
        mock_supervisor.assert_not_called()
        mock_thread.assert_not_called()

        self.assertEqual(self.root_logger.level, logging.WARNING)
        self.assertEqual(self.root_logger.handlers,
                         self.initial_handlers)

    def test_logging_cleanup_on_invalid_config(self):
        with (
            patch("sys.argv", ["taskmaster", "config.yaml"]),
            patch("src.main.configure_logging",
                  side_effect=self.configure_test_logging),
            patch("src.main.load_config",
                  side_effect=ConfigError("Invalid configuration")),
            patch("src.main.Supervisor") as mock_supervisor,
            patch("sys.stderr", new_callable=io.StringIO) as stderr,
        ):
            result = main()

        self.assertEqual(result, 1)
        self.assertIn("Invalid configuration", stderr.getvalue())

        mock_supervisor.assert_not_called()

        logs = self.log_path.read_text(encoding="utf-8")

        self.assertIn("Taskmaster starting", logs)
        self.assertIn("Taskmaster shutting down", logs)

        self.assertEqual(self.root_logger.level, logging.WARNING)
        self.assertEqual(self.root_logger.handlers,
                         self.initial_handlers)


if __name__ == "__main__":
    unittest.main()
