import subprocess
import sys
import threading
import time
import unittest

from engine import proc

PY = sys.executable


def alive(pid):
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


class RunTests(unittest.TestCase):
    def test_collects_output_and_exit_code(self):
        r = proc.run([PY, "-c", "import sys; print('hi'); print('bad', file=sys.stderr); sys.exit(3)"])
        self.assertEqual((r.code, r.stdout.strip(), r.stderr.strip()), (3, "hi", "bad"))

    def test_lines_the_callback_claims_are_not_kept(self):
        seen = []
        r = proc.run([PY, "-c", "print('p:1'); print('keep')"],
                     on_line=lambda l: l.startswith("p:") and not seen.append(l))
        self.assertEqual((seen, r.stdout.strip()), (["p:1"], "keep"))

    def test_cancel_kills_the_tool_and_its_children(self):
        child = "import subprocess,sys,time; c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']);" \
                "print(c.pid, flush=True); time.sleep(60)"
        cancel, pids = threading.Event(), []

        def got(line):
            pids.append(int(line))
            cancel.set()

        started = time.time()
        with self.assertRaises(proc.Cancelled):
            proc.run([PY, "-c", child], on_line=got, cancel=cancel)
        self.assertLess(time.time() - started, 10)
        time.sleep(0.5)
        self.assertFalse(alive(pids[0]))

    def test_a_crashed_tool_is_run_again_but_an_error_is_not(self):
        import tempfile
        from pathlib import Path
        for code, expected in ((-1073741819, 2), (1, 1)):  # an access violation, then a plain error
            with tempfile.TemporaryDirectory() as d:
                script = f"import os; open('runs','a').write('x'); os._exit({code} if len(open('runs').read()) < 2 else 0)"
                result = proc.run_steady([PY, "-c", script], cwd=d)
                self.assertEqual(len((Path(d) / "runs").read_text()), expected)
                self.assertEqual(result.code, 0 if expected == 2 else 1)

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            proc.run([PY, "-c", "import time; time.sleep(30)"], timeout=0.5)

    def test_as_administrator_passes_arguments_and_returns_the_exit_code(self):
        # "open" is the same road without Windows asking for permission.
        code = proc.run_as_administrator([PY, "-c", "import sys; sys.exit(len(sys.argv[1]))", "two words"], 30, verb="open")
        self.assertEqual(code, 9)


if __name__ == "__main__":
    unittest.main()
