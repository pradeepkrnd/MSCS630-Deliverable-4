"""Integration checks against the authenticated shell over a real Linux POSIX PTY."""
import errno
import os
from pathlib import Path
import pty
import re
import select
import signal
import subprocess
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parent
STANDARD = r"pradeepk:[^\r\n]+\$ "
ADMIN = r"admin:[^\r\n]+\$ "


class Terminal:
    def __enter__(self):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(ROOT)
            os.execv(sys.executable, [sys.executable, "-u", "advanced_shell.py", "--speed", "0"])
        self.pending = ""
        return self

    def __exit__(self, *_exc):
        try:
            os.kill(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            os.waitpid(self.pid, 0)
            os.close(self.fd)

    def send(self, text):
        os.write(self.fd, (text + "\n").encode())

    def until(self, pattern):
        deadline = time.monotonic() + 15
        while not (match := re.search(pattern, self.pending)):
            if not select.select([self.fd], [], [], max(0, deadline - time.monotonic()))[0]:
                raise AssertionError(f"Expected {pattern!r}, received {self.pending!r}")
            try:
                chunk = os.read(self.fd, 8192)
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            if not chunk:
                raise AssertionError(f"Terminal closed before {pattern!r}, received {self.pending!r}")
            self.pending += chunk.decode(errors="replace")
        output, self.pending = self.pending[:match.end()], self.pending[match.end():]
        return output

    def log_in(self, name="pradeepk", password="UserShell4!"):
        self.until("Username: ")
        self.send(name)
        self.until("Password: ")
        self.send(password)
        return self.until(ADMIN if name == "admin" else STANDARD)

    def command(self, command, prompt=STANDARD):
        self.send(command)
        return self.until(prompt).split("\r\n", 1)[1]


class ShellTests(unittest.TestCase):
    def test_login_rejects_commands_and_closes_after_three_failures(self):
        with Terminal() as tty:
            for name, password in [("whoami", "wrong"), ("admin", "UserShell4!"),
                                   ("pradeepk", "AdminShell4!")]:
                tty.until("Username: ")
                tty.send(name)
                tty.until("Password: ")
                tty.send(password)
                denied = tty.until("Authentication failed.")
                self.assertNotIn("Authenticated:", denied)
                self.assertNotIn(password, denied)
            tty.until("Login closed after three failed attempts")

    def test_login_requires_terminal(self):
        run = subprocess.run([sys.executable, "advanced_shell.py"], cwd=ROOT,
                             input="whoami\n", text=True, capture_output=True, timeout=5)
        self.assertEqual(run.returncode, 1)
        self.assertIn("interactive terminal is required", run.stderr)

    def test_account_switch_and_execute_only(self):
        with Terminal() as tty:
            self.assertIn("Authenticated: admin (admin)", tty.log_in("admin", "AdminShell4!"))
            self.assertIn("Wrote", tty.command("write /system/config.txt mode=maintenance", ADMIN))
            self.assertIn("System health: OK", tty.command("run /system/health", ADMIN))
            tty.command("chmod 751 /system/health", ADMIN)
            tty.send("logout")
            self.assertIn("Authenticated: pradeepk (standard)", tty.log_in())
            self.assertIn("mode=maintenance", tty.command("cat /system/config.txt"))
            self.assertIn("read denied", tty.command("cat /system/health"))
            self.assertIn("System health: OK", tty.command("run /system/health"))
            self.assertIn("No background jobs", tty.command("jobs"))

    def test_file_permissions_and_directory_traversal(self):
        with Terminal() as tty:
            tty.log_in()
            for command, denial in [
                ("cat /system/private.txt | grep admin", "read denied"),
                ("write /system/config.txt altered", "write denied"),
                ("touch /system/config.txt", "write denied"),
                ("rm /system/config.txt", "write denied"),
                ("mkdir /system/new", "write denied"),
                ("run /system/health", "execute denied"),
                ("chmod 777 /system/config.txt", "chmod denied"),
                ("cat /home/admin/../pradeepk/note", "execute denied"),
                ("cat /etc/passwd", "ERROR: /etc"),
                ("python3", "Unknown command"),
                ("kill 1", "not an active job"),
            ]:
                result = tty.command(command)
                self.assertIn(denial, result)
            self.assertIn("mode=standard", tty.command("cat /system/config.txt"))
            tty.command("mkdir project")
            tty.command("cd project")
            tty.command("touch draft")
            self.assertIn("/home/pradeepk/project", tty.command("pwd"))
            self.assertIn("Wrote", tty.command("write draft 'hello world'"))
            self.assertIn("hello world", tty.command("cat draft"))
            tty.command("chmod 400 draft")
            self.assertIn("write denied", tty.command("write draft changed"))
            tty.command("chmod 600 draft")
            tty.command("rm draft")
            tty.command("cd ..")
            tty.command("rmdir project")
            self.assertNotIn("project\r\n", tty.command("ls"))

    def test_pipeline_chain_and_parser(self):
        with Terminal() as tty:
            tty.log_in()
            self.assertIn("notes.txt\r\n", tty.command("ls /shared | grep txt"))
            self.assertIn("error alpha\r\nerror zeta\r\n",
                          tty.command("cat /shared/events.log|grep error|sort"))
            self.assertIn("a|b & c\r\n", tty.command("echo 'a|b & c' | cat"))
            self.assertIn("a|b\r\n", tty.command(r"echo a\|b | grep '|'"))
            self.assertNotIn("ERROR", tty.command("ls /shared | grep impossible | sort"))
            for command in ("| cat", "echo bad | | sort", "echo bad |", "echo 'unclosed",
                            "echo bad | cd /", "echo bad | cat /system/private.txt",
                            "echo bad | sort &"):
                self.assertIn("ERROR:", tty.command(command))

    def test_foreground_background_stop_resume_kill(self):
        with Terminal() as tty:
            tty.log_in()
            self.assertIn("Done (exit 0)", tty.command("sleep 0.02"))
            launched = tty.command("sleep 20 &")
            self.assertIn("[2] started", launched)
            self.assertIn("Running", tty.command("jobs"))
            tty.send("fg 2")
            tty.until(r"Foreground: \[2\] sleep 20")
            os.write(tty.fd, b"\x1a")
            self.assertIn("Stopped", tty.until(STANDARD))
            self.assertIn("resumed in background", tty.command("bg 2"))
            child = re.search(r"pid=(\d+)", launched)[1]
            self.assertIn("Terminated", tty.command(f"kill {child}"))
            self.assertIn("Done (exit 137)", tty.command("jobs"))

    def test_integrated_scheduler_memory_sync(self):
        with Terminal() as tty:
            tty.log_in()
            self.assertIn("QUANTUM EXPIRED", tty.command("schedule rr 2"))
            self.assertIn("PREEMPT P1", tty.command("schedule priority"))
            for policy, victim in [("fifo", 0), ("lru", 1)]:
                tty.command(f"mem init 2 {policy}")
                tty.command("mem alloc A 3")
                self.assertIn(f"FULL: evict A:{victim}", tty.command("mem access A 0 1 0 2"))
                self.assertIn("released 2 frame(s)", tty.command("mem free A"))
                self.assertIn("frames used 0/2", tty.command("mem status"))
            self.assertIn("VERIFY PASS | delivered=6/6 exactly once", tty.command("sync demo"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
