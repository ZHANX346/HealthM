import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
import healthm_connect as bridge


class RuntimeKeyTests(unittest.TestCase):
    def test_unattended_env_and_no_output(self):
        out = io.StringIO()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-fake-for-test"}, clear=True), \
                patch("sys.stdin.isatty", return_value=False), patch.object(bridge, "getpass") as ask, \
                redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(bridge.runtime_key(), "sk-fake-for-test")
            ask.assert_not_called()
            self.assertNotIn("OPENAI_API_KEY", os.environ)
        self.assertEqual(out.getvalue(), "")

    def test_dedicated_wins(self):
        with patch.dict(os.environ, {"CONTROL_PLANE_API_KEY": "sk-test-only",
                                    "OPENAI_API_KEY": "sk-fake-for-test"}, clear=True):
            self.assertEqual(bridge.runtime_key(), "sk-test-only")
            self.assertFalse(os.environ)

    def test_no_key_noninteractive(self):
        with patch.dict(os.environ, {}, clear=True), patch("sys.stdin.isatty", return_value=False), \
                patch.object(bridge, "getpass") as ask, self.assertRaises(SystemExit):
            bridge.runtime_key()
        ask.assert_not_called()

    def test_admin_not_forwarded(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-admin-fake"}, clear=True), \
                self.assertRaises(SystemExit) as err:
            bridge.runtime_key()
        self.assertNotIn("sk-admin-fake", str(err.exception))

    def test_interactive_fallback(self):
        with patch.dict(os.environ, {}, clear=True), patch("sys.stdin.isatty", return_value=True), \
                patch.object(bridge, "getpass", return_value="sk-test-input") as ask, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(bridge.runtime_key(), "sk-test-input")
            ask.assert_called_once()
