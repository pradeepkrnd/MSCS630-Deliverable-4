#!/usr/bin/env python3
"""Deliverable 4 authenticated shell and subsystem dispatcher (Python 3.10+, POSIX)."""
import argparse
from getpass import GetPassWarning
import math
import os
import shlex
import sys
import time

from jobs import JobController
from memory import Memory, memory_command
from scheduler import demo
from security import FileSystem, MAX_FILE_BYTES, login
from synchronization import sync_command

MAX_LINE = 4096
MAX_STAGES = 16
FILTERS = {"cat", "echo", "grep", "ls", "pwd", "sort", "whoami"}
READERS = {"cat", "grep", "sort"}


def parse(line):
    """Split unquoted operators before applying shlex to each stage's words."""
    if len(line) > MAX_LINE or any(ord(c) < 32 and c != "\t" or ord(c) == 127 for c in line):
        raise ValueError("Invalid or oversized command line")
    quote = None
    escaped = False
    start = 0
    stages = []
    background = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in ("'", '"'):
            quote = char
        elif char in "|&":
            stages.append(shlex.split(line[start:index]))
            start = index + 1
            if char == "&":
                if line[start:].strip():
                    raise ValueError("& is only permitted at the end")
                background = True
                break
    if not background:
        stages.append(shlex.split(line[start:]))
    if not all(stages):
        raise ValueError("Missing command beside pipe or &")
    if len(stages) > MAX_STAGES:
        raise ValueError(f"Use at most {MAX_STAGES} stages")
    return stages, background


def require_args(args, minimum, maximum, usage):
    if not minimum <= len(args) <= maximum:
        raise ValueError(f"Usage: {usage}")


class Session:
    def __init__(self, account, filesystem, speed):
        self.account = account
        self.fs = filesystem
        self.cwd = account.home
        self.speed = speed
        self.memory = Memory()
        self.jobs = JobController()

    def path(self, name, *, missing=False):
        return self.fs.resolve(self.account, self.cwd, name, missing=missing)

    @staticmethod
    def input_text(incoming):
        if incoming is None:
            raise ValueError("This command requires pipeline input or a filename")
        return incoming

    def text_command(self, name, args, incoming):
        match name:
            case "echo":
                return " ".join(args) + "\n"
            case "pwd":
                require_args(args, 0, 0, "pwd")
                return self.cwd + "\n"
            case "whoami":
                require_args(args, 0, 0, "whoami")
                return f"{self.account.name} ({self.account.role})\n"
            case "ls":
                require_args(args, 0, 1, "ls [DIR]")
                return self.fs.list(self.account, self.path(args[0] if args else "."))
            case "cat":
                require_args(args, 0, 1, "cat [FILE]")
                if not args:
                    return self.input_text(incoming)
                path = self.path(args[0])
                node = self.fs.require(self.account, path, 4)
                if node.kind == "directory":
                    raise IsADirectoryError(path)
                return node.content
            case "grep":
                require_args(args, 1, 1, "grep TEXT (literal match)")
                return "".join(line for line in self.input_text(incoming).splitlines(keepends=True)
                               if args[0] in line)
            case "sort":
                require_args(args, 0, 0, "sort")
                return "".join(line + "\n" for line in sorted(self.input_text(incoming).splitlines()))
        raise ValueError(f"Unknown text command: {name}")

    def pipeline(self, stages):
        for index, (name, *args) in enumerate(stages):
            if name not in FILTERS:
                raise ValueError(f"{name} cannot be used in a pipeline")
            if index and (name not in READERS or (name == "cat" and args)):
                raise ValueError(f"{name} does not accept pipeline input with these arguments")
        result = None
        for name, *args in stages:
            result = self.text_command(name, args, result)
            if len(result.encode()) > 2 * MAX_FILE_BYTES:
                raise ValueError("Pipeline text limit exceeded")
        print(result, end="", flush=True)

    def file_command(self, name, args):
        if name == "cd":
            require_args(args, 0, 1, "cd [DIR]")
            path = self.path(args[0] if args else "~")
            self.fs.require(self.account, path, 1, "directory")
            self.cwd = path
            return
        if name == "chmod":
            require_args(args, 2, 2, "chmod MODE PATH")
            self.fs.chmod(self.account, self.path(args[1]), args[0])
            return
        require_args(args, 2 if name == "write" else 1, 1024 if name == "write" else 1,
                     "write FILE TEXT" if name == "write" else f"{name} PATH")
        path = self.path(args[0], missing=name in {"touch", "write", "mkdir"})
        if name == "stat":
            node = self.fs.require(self.account, path)
            print(f"{path} owner={node.owner} mode={node.mode:03o} type={node.kind}")
        elif name == "mkdir":
            self.fs.create(self.account, path, "directory")
        elif name in {"rm", "rmdir"}:
            self.fs.remove(self.account, path, "file" if name == "rm" else "directory", self.cwd)
        else:
            if path not in self.fs.nodes:
                self.fs.create(self.account, path, "file")
            node = self.fs.require(self.account, path, 2, "file")
            if name == "write":
                node.content = " ".join(args[1:]) + "\n"
                print(f"Wrote {path}")
            node.modified = time.time()

    def launch(self, name, args, background):
        if name == "sleep":
            path, worker_args = self.path("/bin/sleep"), args
        else:
            if not args:
                raise ValueError("Usage: run PATH [ARGS]")
            path, worker_args = self.path(args[0]), args[1:]
        node = self.fs.require(self.account, path, 1)
        if node.kind == "report":
            require_args(worker_args, 0, 0, f"run {path}")
            if background:
                raise ValueError("Only the sleep worker can run in the background")
            print(node.content, end="")
        elif node.kind == "worker":
            require_args(worker_args, 1, 1, f"run {path} SECONDS")
            duration = float(worker_args[0])
            if not math.isfinite(duration) or not 0 <= duration <= 300:
                raise ValueError("Sleep duration must be 0..300 seconds")
            self.jobs.start_sleep(duration, background)
        else:
            raise ValueError(f"No registered executable at {path}")

    def run_command(self, line):
        stages, background = parse(line)
        name, *args = stages[0]
        if len(stages) > 1:
            if background:
                raise ValueError("Pipelines run in the foreground")
            self.pipeline(stages)
        elif name in {"run", "sleep"}:
            self.launch(name, args, background)
        elif background:
            raise ValueError("Only the sleep worker can run in the background")
        elif name in FILTERS:
            print(self.text_command(name, args, None), end="")
        else:
            return self.control(name, args)
        return None

    def control(self, name, args):
        match name:
            case "exit" | "logout":
                require_args(args, 0, 0, name)
                return name
            case "jobs" | "fg" | "bg" | "kill":
                self.jobs.command(name, args)
            case "cd" | "chmod" | "mkdir" | "rm" | "rmdir" | "touch" | "write" | "stat":
                self.file_command(name, args)
            case "clear":
                require_args(args, 0, 0, "clear")
                print("\033[2J\033[H", end="", flush=True)
            case "schedule":
                if args and args[0] == "rr" and len(args) <= 2:
                    quantum = float(args[1]) if len(args) == 2 else 2.0
                    if not math.isfinite(quantum) or quantum < 0.1:
                        raise ValueError("Quantum must be finite and at least 0.1")
                    demo("rr", quantum, self.speed)
                elif args == ["priority"]:
                    demo("priority", 2, self.speed)
                else:
                    raise ValueError("Usage: schedule rr [QUANTUM] or schedule priority")
            case "mem":
                if args[:1] == ["init"] and len(args) == 3 and not 1 <= int(args[1]) <= 4096:
                    raise ValueError("Frame count must be 1..4096")
                if args[:1] == ["alloc"] and len(self.memory.processes) >= 256:
                    raise ValueError("Address space limit reached")
                self.memory = memory_command(self.memory, args)
            case "sync":
                sync_command(args)
            case "help":
                require_args(args, 0, 0, "help")
                print(HELP)
            case _:
                raise ValueError(f"Unknown command: {name}")
        return None

    def run(self):
        print(f"Authenticated: {self.account.name} ({self.account.role})")
        print("Type help for commands or logout to switch accounts.")
        try:
            while True:
                try:
                    self.jobs.refresh_jobs()
                    line = input(f"{self.account.name}:{self.cwd}$ ")
                    if line.strip():
                        action = self.run_command(line)
                        if action:
                            return action
                except EOFError:
                    print()
                    return "exit"
                except KeyboardInterrupt:
                    print()
                except (ValueError, OSError, RuntimeError) as exc:
                    print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        finally:
            self.jobs.close()


HELP = """Text: ls [DIR], cat [FILE], grep TEXT, sort, echo TEXT, pwd, whoami
Files: cd [DIR], mkdir DIR, rmdir DIR, touch FILE, rm FILE, stat PATH
       write FILE TEXT, chmod MODE PATH, run PATH [ARGS]
Jobs: sleep SECONDS [&], jobs, fg JOB_ID, bg JOB_ID, kill PID
Scheduling: schedule rr [QUANTUM], schedule priority
Paging: mem init FRAMES fifo|lru, mem alloc PID PAGES, mem access PID PAGE [...]
        mem status, mem free PID
Synchronization: sync demo, sync run CAPACITY PRODUCERS CONSUMERS ITEMS
Session: clear, logout, exit"""


def main():
    parser = argparse.ArgumentParser(description="Authenticated Advanced Shell")
    parser.add_argument("--speed", type=float, default=0.015,
                        help="wall-clock seconds per scheduling time unit (0..1)")
    args = parser.parse_args()
    if not 0 <= args.speed <= 1:
        parser.error("speed must be 0..1")
    if os.name != "posix":
        parser.error("this project requires Linux or macOS")
    print("Advanced Shell / MSCS-630 Deliverable 4")
    filesystem = FileSystem()
    while True:
        try:
            account = login()
            filesystem.require(account, account.home, 1, "directory")
        except (EOFError, KeyboardInterrupt):
            return 1
        except (ValueError, OSError, GetPassWarning) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        if Session(account, filesystem, args.speed).run() == "exit":
            return 0
        print("Signed out.")


if __name__ == "__main__":
    sys.exit(main())
