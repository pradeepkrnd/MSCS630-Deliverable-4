"""Demand paging with a shared frame pool and a selectable global victim policy."""
from collections import OrderedDict, deque
from dataclasses import dataclass, field

PAGE_BYTES = 4096


@dataclass
class AddressSpace:
    pages: int
    resident: dict[int, int] = field(default_factory=dict)
    faults: int = 0


@dataclass(frozen=True)
class Access:
    frame: int
    fault: bool
    victim: tuple[str, int] | None = None


class Memory:
    def __init__(self, frames: int = 3, policy: str = "fifo"):
        if frames < 1 or policy not in ("fifo", "lru"):
            raise ValueError("Use a positive frame count and policy fifo or lru")
        self.capacity = frames
        self.policy = policy
        self.processes: dict[str, AddressSpace] = {}
        self.free_frames = deque(range(frames))
        self.replacement_order: OrderedDict[tuple[str, int], int] = OrderedDict()
        self.hits = self.faults = self.evictions = 0

    def allocate(self, pid: str, pages: int) -> None:
        if not pid or pid in self.processes or pages < 1:
            raise ValueError("Use a new process ID and a positive page count")
        self.processes[pid] = AddressSpace(pages)

    def _space(self, pid: str) -> AddressSpace:
        if pid not in self.processes:
            raise ValueError(f"Unknown memory process {pid}")
        return self.processes[pid]

    def release(self, pid: str) -> int:
        space = self._space(pid)
        for page, frame in space.resident.items():
            del self.replacement_order[pid, page]
            self.free_frames.append(frame)
        del self.processes[pid]
        return len(space.resident)

    def access(self, pid: str, page: int) -> Access:
        space = self._space(pid)
        if not 0 <= page < space.pages:
            raise ValueError(f"Page {page} is outside {pid}'s range 0..{space.pages - 1}")
        key = (pid, page)
        if page in space.resident:
            self.hits += 1
            if self.policy == "lru":
                self.replacement_order.move_to_end(key)
            return Access(space.resident[page], fault=False)

        self.faults += 1
        space.faults += 1
        victim = None
        if self.free_frames:
            frame = self.free_frames.popleft()
        else:
            victim, frame = self.replacement_order.popitem(last=False)
            victim_pid, victim_page = victim
            del self.processes[victim_pid].resident[victim_page]
            self.evictions += 1
        space.resident[page] = frame
        self.replacement_order[key] = frame
        return Access(frame, fault=True, victim=victim)

    def status(self) -> None:
        occupied = len(self.replacement_order)
        print(f"{self.policy.upper()} | frames used {occupied}/{self.capacity} "
              f"({occupied * PAGE_BYTES:,} B) | hits={self.hits} "
              f"faults={self.faults} evictions={self.evictions}")
        for pid, space in self.processes.items():
            resident = len(space.resident)
            print(f"  {pid}: virtual={space.pages} pages ({space.pages * PAGE_BYTES:,} B) "
                  f"resident={resident} frames ({resident * PAGE_BYTES:,} B) "
                  f"faults={space.faults}")
        order = " -> ".join(f"{pid}:{page}@F{frame}" for (pid, page), frame
                            in self.replacement_order.items())
        print(f"  victim order: {order or '(empty)'}")


def memory_command(memory: Memory, args: list[str]) -> Memory:
    match args:
        case ["init", frames, policy]:
            memory = Memory(int(frames), policy.lower())
            print(f"RESET {memory.policy.upper()} | {memory.capacity} frames x {PAGE_BYTES:,} B")
        case ["alloc", pid, count]:
            pages = int(count)
            memory.allocate(pid, pages)
            print(f"ALLOC {pid}: {pages} virtual pages ({pages * PAGE_BYTES:,} B); demand paging")
        case ["access", pid, *pages] if pages:
            for page in map(int, pages):
                result = memory.access(pid, page)
                event = "FAULT" if result.fault else "HIT"
                detail = ""
                if result.victim is not None:
                    victim_pid, victim_page = result.victim
                    detail = f" | FULL: evict {victim_pid}:{victim_page} ({memory.policy.upper()})"
                print(f"{event:<5} {pid}:{page} -> frame {result.frame}{detail}")
        case ["free", pid]:
            released = memory.release(pid)
            print(f"FREE {pid}: released {released} frame(s) ({released * PAGE_BYTES:,} B)")
        case ["status"]:
            memory.status()
        case _:
            raise ValueError("Usage: mem init FRAMES fifo|lru | mem alloc PID COUNT | "
                             "mem access PID PAGE [PAGE ...] | mem free PID | mem status")
    return memory
