# Advanced Shell — Deliverable 4

## Run

Use a Linux terminal with Python 3.10 or newer. The code uses the Python standard library. POSIX process groups and terminal signals are required. Linux with Python 3.12 was used for verification. Windows users can connect to a Linux host with PuTTY or use a Linux terminal in WSL.

Extract the archive and open a terminal in `MSCS630_Deliverable4`. Run:

```sh
python3 advanced_shell.py
```

| Demo account | Password | Role |
| --- | --- | --- |
| `admin` | `AdminShell4!` | Administrator |
| `pradeepk` | `UserShell4!` | Standard |

These are disposable project credentials. The password prompt hides keystrokes. Use `logout` to switch accounts while retaining the same virtual files, or `exit` to end the program. Restarting the program restores the initial file tree. Use `help` to display the command list.

## Reproduce the final deliverable

| Feature | Commands and expected result |
| --- | --- |
| Two-stage pipe | `ls /shared \| grep txt` prints `notes.txt`. For the prompt's literal example, run `cd /shared` first and enter `ls \| grep txt`. |
| Three-stage pipe | `cat /shared/events.log \| grep error \| sort` prints `error alpha` then `error zeta`. |
| Login required | Enter a wrong password, then log in as each account and run `whoami`. Three consecutive failures end the program. |
| Standard file access | As `pradeepk`, run `cat /system/config.txt`, `write /system/config.txt changed`, `cat /system/private.txt \| grep admin`, and `run /system/health`. The read of the public config succeeds. The next three are denied. `write draft.txt working-note` and `cat draft.txt` succeed in the standard user's home. |
| Admin and execute-only access | Run `logout` and log in as admin. Run `write /system/config.txt mode=maintenance`, `cat /system/private.txt`, `run /system/health`, and `chmod 751 /system/health`. Switch to `pradeepk` in the same program. The config change is visible. `cat /system/health` is denied while `run /system/health` succeeds. |
| Job control | In a fresh session, run `sleep 0.1`, `sleep 120 &`, and `jobs`. Use the displayed job ID with `fg`, press Ctrl+Z to stop the worker, and use `bg` with the same ID to resume it. Run `kill PID` with the worker PID from `jobs`. |
| Scheduling | Run `schedule rr 2` and `schedule priority` to show rotation, preemption, and waiting, turnaround, and response times. `--speed 0` removes timer delay for testing. |
| Memory | Run `mem init 2 fifo`, `mem alloc A 3`, `mem access A 0 1 0 2`, `mem free A`, and `mem status`. Repeat with `lru`. FIFO evicts A:0 and LRU evicts A:1. Both release their two frames. |
| Synchronization | Run `sync demo` to observe real producer and consumer child processes sharing a two-slot ring. The final line verifies six deliveries and a final depth of zero. |

## Verify

```sh
python3 -m unittest discover -v
```

The test suite exercises the inherited scheduling, memory, and synchronization modules and drives the authenticated application through a real POSIX pseudo-terminal. Screenshots and terminal transcripts from the executed demonstration are in `pradeepk/`. The test output is in `pradeepk/00_verification.txt`.

## Source files

| File | Responsibility |
| --- | --- |
| `advanced_shell.py` | Login entry point, authenticated sessions, command parsing, pipeline execution, and subsystem dispatch |
| `security.py` | Demo account verification, virtual filesystem, and centralized access checks |
| `jobs.py` | POSIX worker launch, reaping and job control carried forward from Deliverable 1 |
| `scheduler.py` | Round-Robin and preemptive priority scheduler carried forward from Deliverables 2–3 |
| `memory.py` | Demand paging and FIFO/LRU replacement carried forward from Deliverable 3 |
| `synchronization.py` | Shared ring buffer with semaphores and mutex carried forward from Deliverable 3 |
| `test_scheduler.py`, `test_deliverable3.py`, `test_deliverable4.py` | Automated regression and integration tests |

File modes use owner/other bits. The reserved middle octal digit is displayed for conventional notation. The administrator role can change modes when the path is reachable, and normal operations still require the relevant permission bits. Executables are registered project commands. Virtual files and application identities live inside one shell program, with the OS account controlling the interpreter and source files. The scheduling clock and paging frames are classroom models. Background execution is available for the controlled sleep worker. Pipelines run in the foreground with bounded, sequential text handoff. `grep` matches literal, case-sensitive substrings and `sort` orders text lines.
