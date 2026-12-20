import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from engine import proc, system

PY = sys.executable


def alive(pid):
    if system.MAC:
        return subprocess.run(["/bin/ps", "-p", str(pid)], capture_output=True).returncode == 0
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

    def test_temporary_files_stay_in_the_working_folder(self):
        with tempfile.TemporaryDirectory() as work:
            r = proc.run([PY, "-c", "import tempfile; print(tempfile.gettempdir())"], cwd=work)
            self.assertTrue(Path(r.stdout.strip()).samefile(work))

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
        crash = "os.kill(os.getpid(), 9)" if system.MAC else "os._exit(-1073741819)"  # an access violation
        for end, expected in ((crash, 2), ("os._exit(1)", 1)):
            with tempfile.TemporaryDirectory() as d:
                script = f"import os\nopen('runs','a').write('x')\nif len(open('runs').read()) < 2: {end}"
                result = proc.run_steady([PY, "-c", script], cwd=d)
                self.assertEqual(len((Path(d) / "runs").read_text()), expected)
                self.assertEqual(result.code, 0 if expected == 2 else 1)

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            proc.run([PY, "-c", "import time; time.sleep(30)"], timeout=0.5)

    def test_tools_end_when_the_app_itself_dies(self):
        app = ("import sys; from engine import proc; "
               "proc.run([sys.executable, '-c', 'import os, time; print(os.getpid(), flush=True); time.sleep(60)'], "
               "on_line=lambda line: print(line, flush=True))")
        p = subprocess.Popen([PY, "-c", app], stdout=subprocess.PIPE, text=True, cwd=Path(__file__).parent.parent)
        tool = int(p.stdout.readline())
        self.assertTrue(alive(tool))
        p.kill()
        p.wait()
        p.stdout.close()
        time.sleep(1)
        self.assertFalse(alive(tool))

    def test_low_priority(self):
        look = "import os; print(os.getpriority(os.PRIO_PROCESS, 0))" if system.MAC else \
            "import ctypes; k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p; " \
            "print(k.GetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess())))"
        r = proc.run([PY, "-c", "import time; time.sleep(0.5); " + look], low_priority=True)
        self.assertEqual(r.stdout.strip(), "10" if system.MAC else str(subprocess.BELOW_NORMAL_PRIORITY_CLASS))

    @unittest.skipIf(system.MAC, "only Windows has this")
    def test_as_administrator_passes_arguments_and_returns_the_exit_code(self):
        # "open" is the same road without Windows asking for permission.
        code = system.run_as_administrator([PY, "-c", "import sys; sys.exit(len(sys.argv[1]))", "two words"], 30, verb="open")
        self.assertEqual(code, 9)


if __name__ == "__main__":
    unittest.main()
