"""Offline diagnostic policy tests with fictional provider responses."""
import contextlib
import io
import unittest
from unittest.mock import Mock

from experiments.gemini_diagnose import check, explain


NATIVE_OK = {"candidates": [{"content": {"parts": [{"text": "READY"}]}}]}
COMPAT_OK = {"choices": [{"message": {"content": "READY"}}]}
UNAVAILABLE = {"error": {"status": "UNAVAILABLE", "message": "temporarily overloaded; fictional-secret"}}


class DiagnosticTests(unittest.TestCase):
    def run_check(self, responses):
        call, sleep = Mock(side_effect=responses), Mock()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            result = check("synthetic-key", "gemini-4-hydrogen", call, sleep)
        return result, call, sleep, out.getvalue()

    def test_both_endpoints(self):
        result, call, sleep, _ = self.run_check([(200, {}), (200, NATIVE_OK), (200, COMPAT_OK)])
        self.assertEqual(result, "pass")
        self.assertEqual(call.call_count, 3)
        self.assertTrue(call.call_args.kwargs["compatible"])
        sleep.assert_called_once_with(16)

    def test_503_native_and_compatible(self):
        result, call, _, out = self.run_check([(200, {}), (503, UNAVAILABLE), (503, UNAVAILABLE)])
        self.assertEqual(result, "compat-failed")
        self.assertEqual(call.call_count, 3)
        self.assertIn("HTTP 503 UNAVAILABLE", out)
        self.assertNotIn("fictional-secret", out)

    def test_503_native_compatible_works(self):
        result, _, _, _ = self.run_check([(200, {}), (503, UNAVAILABLE), (200, COMPAT_OK)])
        self.assertEqual(result, "pass")

    def test_429_stops_without_extra_generation(self):
        result, call, sleep, _ = self.run_check([(200, {}), (429, {})])
        self.assertEqual(result, "stop")
        self.assertEqual(call.call_count, 2)
        sleep.assert_not_called()

    def test_error_does_not_echo_provider_messages(self):
        self.assertNotIn("fictional-secret", explain(503, UNAVAILABLE))
        self.assertIn("capacity/overload indicated", explain(503, UNAVAILABLE))

    def test_timeout_is_not_an_http_status(self):
        result, call, sleep, out = self.run_check([(200, {}), (0, {})])
        self.assertEqual(result, "stop")
        self.assertEqual(call.call_count, 2)
        self.assertIn("no HTTP response received", out)
        self.assertNotIn("HTTP 0", out)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
