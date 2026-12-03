import os
import sys
import unittest

from iskra.documents.windows_job import run_windows_job


@unittest.skipUnless(os.name == "nt", "Windows required")
class WindowsJobTests(unittest.TestCase):

    def run_code(self, code, **kwargs):
        return run_windows_job(
            [sys._base_executable, "-I", "-S", "-c", code],
            **kwargs,
        )

    def test_normal_execution(self):
        result = self.run_code("raise SystemExit(42)")
        self.assertEqual(result["reason"], "COMPLETED")
        self.assertEqual(result["exit_code"], 42)

    def test_cpu_watchdog(self):
        result = self.run_code(
            "while True: pass",
            cpu_seconds=2,
            timeout_seconds=10,
        )
        self.assertEqual(result["reason"], "CPU_LIMIT")
        self.assertEqual(result["exit_code"], 99)
        self.assertGreaterEqual(result["cpu_seconds"], 2)
        self.assertLessEqual(result["cpu_seconds"], 2.5)

    def test_wall_timeout(self):
        result = self.run_code(
            "import time; time.sleep(60)",
            timeout_seconds=2,
        )
        self.assertEqual(result["reason"], "WALL_TIMEOUT")
        self.assertEqual(result["exit_code"], 98)

    def test_memory_limit(self):
        code = (
            "try:\n"
            "    data = bytearray(192 * 1024 * 1024)\n"
            "except MemoryError:\n"
            "    raise SystemExit(43)\n"
            "raise SystemExit(44)\n"
        )
        result = self.run_code(code)
        self.assertEqual(result["exit_code"], 43)

    def test_child_process_limit(self):
        code = (
            "import sys, subprocess\n"
            "try:\n"
            "    p = subprocess.Popen("
            "[sys.executable, '-c', 'pass'])\n"
            "except OSError as exc:\n"
            "    if exc.winerror in (5, 1816):\n"
            "        raise SystemExit(45)\n"
            "    raise\n"
            "p.wait(timeout=3)\n"
            "raise SystemExit(46)\n"
        )
        result = self.run_code(code)
        self.assertEqual(result["exit_code"], 45)

    def test_successful_result_accepted(self):
        result = self.run_code("pass")
        self.assertTrue(result["accepted"])

    def test_failed_result_rejected(self):
        result = self.run_code("raise SystemExit(42)")
        self.assertFalse(result["accepted"])

    def test_cpu_result_rejected(self):
        result = self.run_code(
            "while True: pass",
            cpu_seconds=1,
            timeout_seconds=5,
        )
        self.assertEqual(result["reason"], "CPU_LIMIT")
        self.assertFalse(result["accepted"])

    def test_timeout_result_rejected(self):
        result = self.run_code(
            "import time; time.sleep(60)",
            timeout_seconds=1,
        )
        self.assertEqual(result["reason"], "WALL_TIMEOUT")
        self.assertFalse(result["accepted"])

    def test_invalid_cpu_limit(self):
        with self.assertRaises(ValueError):
            self.run_code("pass", cpu_seconds=0)

    def test_invalid_timeout(self):
        with self.assertRaises(ValueError):
            self.run_code("pass", timeout_seconds=0)

    def test_invalid_memory_limit(self):
        with self.assertRaises(ValueError):
            self.run_code("pass", memory_limit_bytes=1)

    def test_relative_executable_rejected(self):
        with self.assertRaises(ValueError):
            run_windows_job(["python.exe", "-c", "pass"])


if __name__ == "__main__":
    unittest.main()
