"""Round-Robin and preemptive priority scheduler carried forward from Deliverable 3."""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import heapq
import math
import time

EPS = 1e-8

@dataclass
class Process:
    pid: str
    arrival: float
    burst: float
    priority: int = 5  # smaller number = higher priority
    remaining: float = 0.0
    first_start: float | None = None
    completion: float | None = None
    order: int = 0

    def __post_init__(self):
        if self.arrival < 0 or self.burst <= 0:
            raise ValueError('arrival must be >= 0 and burst must be > 0')
        self.remaining = self.burst

class Scheduler:
    def __init__(self, specs: list[Process], speed: float = 0.015, tick: float = 0.25):
        if not specs or speed < 0 or tick <= 0:
            raise ValueError('supply processes, speed >= 0, tick > 0')
        if len({p.pid for p in specs}) != len(specs):
            raise ValueError('duplicate process IDs')
        self.processes = sorted(specs, key=lambda p: (p.arrival, p.order))
        self.speed, self.tick = speed, tick
        self.clock = 0.0
        self.log = []
        self.timeline: list[tuple[float,float,str]] = []

    def emit(self, message: str):
        line = f'[t={self.clock:5.2f}] {message}'
        self.log.append(line)
        print(line, flush=True)

    def advance(self, duration: float):
        if duration < -EPS:
            raise ValueError('clock cannot go backwards')
        if self.speed > 0 and duration > EPS:
            time.sleep(self.speed * duration)
        self.clock += max(0.0, duration)

    def report(self):
        print('\nPID   ARR   CPU  PRI  FIRST  FINISH   WAIT   TURN  RESP')
        total = [0.,0.,0.]
        for p in sorted(self.processes, key=lambda x: x.order):
            if p.completion is None or p.first_start is None:
                raise RuntimeError('unfinished process')
            turnaround = p.completion-p.arrival
            wait = turnaround-p.burst
            response = p.first_start-p.arrival
            total[0] += wait; total[1] += turnaround; total[2] += response
            print(f'{p.pid:<5} {p.arrival:4.1f} {p.burst:5.1f} {p.priority:4d} {p.first_start:6.2f} {p.completion:7.2f} {wait:6.2f} {turnaround:6.2f} {response:5.2f}')
        n=len(self.processes)
        print(f'AVERAGES: waiting={total[0]/n:.2f} turnaround={total[1]/n:.2f} response={total[2]/n:.2f} simulated-time-units')
        print('FORMULAS: turnaround=completion-arrival; waiting=turnaround-CPU; response=first-start-arrival')
        return tuple(x/n for x in total)

    def rr(self, quantum: float):
        if not math.isfinite(quantum) or quantum <= EPS:
            raise ValueError('quantum must be finite and > 0.00000001')
        self.emit(f'ROUND ROBIN quantum={quantum:g}; ready queue=FIFO')
        ready=deque(); idx=0; ps=self.processes
        def admit():
            nonlocal idx
            while idx < len(ps) and ps[idx].arrival <= self.clock+EPS:
                ready.append(ps[idx]); self.emit(f'ARRIVE {ps[idx].pid} -> ready queue'); idx+=1
        while idx < len(ps) or ready:
            admit()
            if not ready:
                self.emit(f'IDLE until t={ps[idx].arrival:.2f}'); self.advance(ps[idx].arrival-self.clock); admit()
            p=ready.popleft()
            if p.first_start is None: p.first_start=self.clock
            start=self.clock
            run=min(quantum,p.remaining)
            self.emit(f'DISPATCH {p.pid} remaining={p.remaining:.2f}; ready={[x.pid for x in ready]}')
            # Timer models actual execution. Newly arrived jobs join queue BEFORE
            # preempted task is re-enqueued, matching RR FIFO semantics.
            self.advance(run); p.remaining=max(0.0,p.remaining-run)
            self.timeline.append((start,self.clock,p.pid))
            admit()
            if p.remaining <= EPS:
                p.completion=self.clock; self.emit(f'COMPLETE {p.pid}; remove from queue')
            else:
                ready.append(p); self.emit(f'QUANTUM EXPIRED {p.pid} remaining={p.remaining:.2f}; requeue -> {[x.pid for x in ready]}')
        return self.report()

    def priority(self):
        self.emit('PREEMPTIVE PRIORITY (smaller number = higher); ties=FCFS by arrival/order')
        heap=[]; idx=0; ps=self.processes; running=None
        def admit():
            nonlocal idx
            while idx < len(ps) and ps[idx].arrival <= self.clock+EPS:
                p=ps[idx]; heapq.heappush(heap,(p.priority,p.arrival,p.order,p))
                self.emit(f'ARRIVE {p.pid} priority={p.priority} -> heap'); idx+=1
        while idx < len(ps) or heap or running is not None:
            admit()
            if running is not None and heap and heap[0][0] < running.priority:
                highest=heap[0][3]
                self.emit(f'PREEMPT {running.pid}(priority={running.priority}) for {highest.pid}(priority={highest.priority})')
                heapq.heappush(heap,(running.priority,running.arrival,running.order,running)); running=None
            if running is None:
                if not heap:
                    self.emit(f'IDLE until t={ps[idx].arrival:.2f}'); self.advance(ps[idx].arrival-self.clock); admit()
                running=heapq.heappop(heap)[3]
                if running.first_start is None: running.first_start=self.clock
                self.emit(f'DISPATCH {running.pid} priority={running.priority} remaining={running.remaining:.2f}')
            # Wait only until next arrival or process completion, in short timer
            # ticks. A newly arriving higher-priority task interrupts at its arrival.
            next_arrival=ps[idx].arrival if idx<len(ps) else float('inf')
            duration=min(self.tick,running.remaining,max(0.,next_arrival-self.clock))
            if duration <= EPS:
                admit(); continue
            start=self.clock; self.advance(duration)
            running.remaining=max(0.0,running.remaining-duration)
            if self.timeline and self.timeline[-1][2]==running.pid and abs(self.timeline[-1][1]-start)<EPS:
                self.timeline[-1]=(self.timeline[-1][0],self.clock,running.pid)
            else: self.timeline.append((start,self.clock,running.pid))
            if running.remaining <= EPS:
                running.completion=self.clock; self.emit(f'COMPLETE {running.pid}; remove from heap'); running=None
        return self.report()


def demo(name: str, quantum: float, speed: float):
    if name=='rr':
        specs=[Process('P1',0,5,3,order=0),Process('P2',0,3,2,order=1),Process('P3',1,2,1,order=2)]
        return Scheduler(specs,speed).rr(quantum)
    specs=[Process('P1',0,6,5,order=0),Process('P2',1,2,1,order=1),Process('P3',1,3,3,order=2),Process('P4',2,1,1,order=3)]
    return Scheduler(specs,speed).priority()

