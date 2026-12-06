"""POSIX child process tracking adapted from Deliverable 1 job control."""
import os
import signal
import subprocess
import sys
from dataclasses import dataclass

@dataclass
class Job:
    number: int
    pid: int
    pgid: int
    command: str
    process: subprocess.Popen
    status: str = 'Running'
    return_code: int | None = None

class JobController:
    def __init__(self):
        self.jobs = {}
        self.next_job = 1
        self.foreground_pgid = None
        signal.signal(signal.SIGINT, self._forward_signal)
        signal.signal(signal.SIGTSTP, self._forward_signal)

    def _forward_signal(self, signum, _frame):
        if self.foreground_pgid is not None:
            try:
                os.killpg(self.foreground_pgid,
                          signal.SIGSTOP if signum == signal.SIGTSTP else signum)
            except ProcessLookupError:
                pass
        elif signum == signal.SIGINT:
            raise KeyboardInterrupt

    def refresh_jobs(self):
        for job in self.jobs.values():
            if job.status == 'Done':
                continue
            try:
                pid, status = os.waitpid(job.pid, os.WNOHANG | os.WUNTRACED | os.WCONTINUED)
            except ChildProcessError:
                continue
            if pid:
                self._update_job(job, status)

    @staticmethod
    def _update_job(job, status):
        if os.WIFEXITED(status):
            job.status = 'Done'
            job.return_code = os.WEXITSTATUS(status)
            job.process.returncode = job.return_code
        elif os.WIFSIGNALED(status):
            job.status = 'Done'
            job.return_code = 128 + os.WTERMSIG(status)
            job.process.returncode = -os.WTERMSIG(status)
        elif os.WIFSTOPPED(status):
            job.status = 'Stopped'
        elif os.WIFCONTINUED(status):
            job.status = 'Running'

    def _wait_foreground(self, job):
        self.foreground_pgid = job.pgid
        try:
            while job.status == 'Running':
                try:
                    pid, status = os.waitpid(job.pid, os.WUNTRACED)
                    if pid:
                        self._update_job(job, status)
                except InterruptedError:
                    continue
                except ChildProcessError:
                    job.status = 'Done'
                    break
        finally:
            self.foreground_pgid = None
        if job.status == 'Stopped':
            print(f'[{job.number}] Stopped  {job.command}')
        elif job.return_code not in (None, 0):
            print(f'[exit status {job.return_code}]')

    @staticmethod
    def _require(args, min_count, max_count=None, usage=''):
        if len(args) < min_count or (max_count is not None and len(args) > max_count):
            raise ValueError(f'usage: {usage}')

    def _job_from_arg(self, args, usage):
        self._require(args, 1, 1, usage)
        raw = args[0].lstrip('%')
        if not raw.isdecimal():
            raise ValueError('job ID must be a positive integer')
        self.refresh_jobs()
        job = self.jobs.get(int(raw))
        if not job:
            raise ValueError(f'job {raw} does not exist')
        return job

    def start_sleep(self, duration, background):
        self.refresh_jobs()
        if len(self.jobs) >= 128:
            completed = next((key for key, job in self.jobs.items() if job.status == "Done"), None)
            if completed is None:
                raise ValueError("Active job limit reached")
            del self.jobs[completed]
        # The only child worker receives one validated numeric argument.
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", "import sys, time; time.sleep(float(sys.argv[1]))",
             str(duration)], stdin=subprocess.DEVNULL, start_new_session=True,
        )
        job = Job(self.next_job, process.pid, process.pid, f"sleep {duration:g}", process)
        self.jobs[job.number] = job
        self.next_job += 1
        if background:
            print(f"[{job.number}] started pid={job.pid} {job.command}")
        else:
            print(f"Foreground: [{job.number}] pid={job.pid} {job.command}")
            self._wait_foreground(job)
            if job.status == "Done":
                print(f"[{job.number}] Done (exit {job.return_code})")
                del self.jobs[job.number]

    def command(self, name, args):
        self._require(args, int(name != "jobs"), int(name != "jobs"),
                      name if name == "jobs" else f"{name} ID")
        self.refresh_jobs()
        if name == "jobs":
            if not self.jobs:
                print("No background jobs")
            for job in self.jobs.values():
                suffix = f" (exit {job.return_code})" if job.status == "Done" else ""
                print(f"[{job.number}] pid={job.pid} {job.status}{suffix}  {job.command}")
            return
        if name == "kill":
            pid = int(args[0])
            child = next((job for job in self.jobs.values()
                          if job.pid == pid and job.status != "Done"), None)
            if child is None:
                raise ValueError("PID is not an active job in this session")
            os.killpg(child.pgid, signal.SIGKILL)
            _, status = os.waitpid(child.pid, 0)
            self._update_job(child, status)
            print(f"[{child.number}] Terminated pid={pid}")
            return
        job = self._job_from_arg(args, f"{name} JOB_ID")
        if job.status == "Done":
            raise ValueError(f"Job {job.number} has already finished")
        if job.status == "Stopped":
            os.killpg(job.pgid, signal.SIGCONT)
            job.status = "Running"
        elif name == "bg":
            raise ValueError("Only stopped jobs can be resumed in the background")
        if name == "bg":
            print(f"[{job.number}] resumed in background: {job.command}")
        else:
            print(f"Foreground: [{job.number}] {job.command}")
            self._wait_foreground(job)
            if job.status == "Done":
                print(f"[{job.number}] Done (exit {job.return_code})")

    def close(self):
        self.refresh_jobs()
        for job in self.jobs.values():
            if job.status == "Done":
                continue
            try:
                os.killpg(job.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            _, status = os.waitpid(job.pid, 0)
            self._update_job(job, status)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
