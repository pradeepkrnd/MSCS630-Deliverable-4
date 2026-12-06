"""Bounded producer-consumer ring using shared memory across OS processes."""
from dataclasses import dataclass
import multiprocessing as mp
import os
import time

STOP = -1


@dataclass(frozen=True)
class SyncResult:
    inputs: tuple[int, ...]
    outputs: tuple[int, ...]
    max_depth: int
    final_depth: int
    producer_waits: int
    consumer_waits: int

    @property
    def verified(self) -> bool:
        return tuple(sorted(self.outputs)) == self.inputs and self.final_depth == 0


class SharedBuffer:
    def __init__(self, context, capacity: int, total: int, verbose: bool):
        self.capacity = capacity
        self.verbose = verbose
        self.slots = context.RawArray("i", capacity)
        self.outputs = context.RawArray("i", total)
        self.read_at = context.RawValue("i", 0)
        self.write_at = context.RawValue("i", 0)
        self.depth = context.RawValue("i", 0)
        self.peak = context.RawValue("i", 0)
        self.consumed = context.RawValue("i", 0)
        self.producer_waits = context.RawValue("i", 0)
        self.consumer_waits = context.RawValue("i", 0)
        self.full_observed = context.Event()
        self.empty = context.Semaphore(capacity)
        self.full = context.Semaphore(0)
        self.mutex = context.Lock()

    def log(self, message: str) -> None:
        if self.verbose:
            print(message, flush=True)

    def _reserve(self, semaphore, waits, actor: str, reason: str, deadline: float) -> None:
        if semaphore.acquire(block=False):
            return
        if not self.mutex.acquire(timeout=max(0, deadline - time.monotonic())):
            raise TimeoutError(f"{actor} waiting for buffer mutex")
        try:
            waits.value += 1
            self.log(f"{actor} WAIT {reason} (no semaphore permit)")
        finally:
            self.mutex.release()
        if reason == "full":
            self.full_observed.set()
        if not semaphore.acquire(timeout=max(0, deadline - time.monotonic())):
            raise TimeoutError(f"{actor} waiting for buffer: {reason}")

    def put(self, item: int, actor: str, deadline: float) -> None:
        self._reserve(self.empty, self.producer_waits, actor, "full", deadline)
        if not self.mutex.acquire(timeout=max(0, deadline - time.monotonic())):
            self.empty.release()
            raise TimeoutError(f"{actor} waiting for buffer mutex")
        try:
            self.slots[self.write_at.value] = item
            self.write_at.value = (self.write_at.value + 1) % self.capacity
            self.depth.value += 1
            self.peak.value = max(self.peak.value, self.depth.value)
            self.log(f"{actor} PUT {'STOP' if item == STOP else item} | "
                     f"depth={self.depth.value}/{self.capacity}")
        finally:
            self.mutex.release()
            self.full.release()

    def take(self, actor: str, deadline: float) -> int:
        self._reserve(self.full, self.consumer_waits, actor, "empty", deadline)
        if not self.mutex.acquire(timeout=max(0, deadline - time.monotonic())):
            self.full.release()
            raise TimeoutError(f"{actor} waiting for buffer mutex")
        try:
            item = self.slots[self.read_at.value]
            self.read_at.value = (self.read_at.value + 1) % self.capacity
            self.depth.value -= 1
            if item != STOP:
                self.outputs[self.consumed.value] = item
                self.consumed.value += 1
            self.log(f"{actor} GET {'STOP' if item == STOP else item} | "
                     f"depth={self.depth.value}/{self.capacity}")
            return item
        finally:
            self.mutex.release()
            self.empty.release()


def _produce(buffer: SharedBuffer, index: int, items: int, deadline: float) -> None:
    actor = f"P{index + 1}[{os.getpid()}]"
    for item in range(index * items + 1, (index + 1) * items + 1):
        buffer.put(item, actor, deadline)


def _consume(buffer: SharedBuffer, index: int, deadline: float) -> None:
    actor = f"C{index + 1}[{os.getpid()}]"
    while buffer.take(actor, deadline) != STOP:
        pass


def _join(process, deadline: float) -> None:
    process.join(max(0, deadline - time.monotonic()))
    if process.exitcode != 0:
        raise RuntimeError(f"{process.name} did not finish successfully ({process.exitcode})")


def producer_consumer(capacity=2, producers=2, consumers=2, items=3, *,
                      show_full=False, verbose=True, timeout=12) -> SyncResult:
    if not 1 <= capacity <= 256 or not 1 <= producers <= 8 or not 1 <= consumers <= 8:
        raise ValueError("Capacity must be 1..256 and each worker count must be 1..8")
    if not 1 <= items <= 1000 or timeout <= 0:
        raise ValueError("Items per producer must be 1..1000 and timeout must be positive")
    total = producers * items
    context = mp.get_context("spawn")
    buffer = SharedBuffer(context, capacity, total, verbose)
    deadline = time.monotonic() + timeout
    readers = [context.Process(target=_consume, name=f"C{i + 1}", args=(buffer, i, deadline))
               for i in range(consumers)]
    writers = [context.Process(target=_produce, name=f"P{i + 1}",
                               args=(buffer, i, items, deadline)) for i in range(producers)]
    started = []

    def start(group):
        for process in group:
            process.start()
            started.append(process)

    buffer.log(f"PRODUCER-CONSUMER | capacity={capacity} | producers={producers} "
               f"consumers={consumers} | items={total}")
    try:
        if show_full and total > capacity:
            start(writers)
            if not buffer.full_observed.wait(max(0, deadline - time.monotonic())):
                raise TimeoutError("No producer reached the full-buffer demonstration")
            start(readers)
        else:
            start(readers)
            start(writers)
        for writer in writers:
            _join(writer, deadline)
        for _ in readers:
            buffer.put(STOP, "shell", deadline)
        for reader in readers:
            _join(reader, deadline)
    finally:
        for process in started:
            if process.is_alive():
                process.terminate()
        for process in started:
            process.join(1)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()

    result = SyncResult(tuple(range(1, total + 1)), tuple(buffer.outputs[:buffer.consumed.value]),
                        buffer.peak.value, buffer.depth.value, buffer.producer_waits.value,
                        buffer.consumer_waits.value)
    if not result.verified or result.max_depth > capacity:
        raise RuntimeError("Buffer invariant failed")
    buffer.log(f"VERIFY PASS | delivered={len(result.outputs)}/{total} exactly once | "
               f"peak={result.max_depth}/{capacity} | final depth={result.final_depth}")
    return result


def sync_command(args: list[str]) -> None:
    match args:
        case ["demo"]:
            producer_consumer(show_full=True)
        case ["run", capacity, producers, consumers, items]:
            producer_consumer(int(capacity), int(producers), int(consumers), int(items))
        case _:
            raise ValueError("Usage: sync demo | sync run CAPACITY PRODUCERS CONSUMERS ITEMS_PER_PRODUCER")
