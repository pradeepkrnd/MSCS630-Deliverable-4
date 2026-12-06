"""Repeatable correctness tests; tests use zero wall-clock delay."""
import contextlib
import io
import unittest
from scheduler import Scheduler, Process
class SchedulingTests(unittest.TestCase):
    def run_silent(self, scheduler, algorithm, *args):
        with contextlib.redirect_stdout(io.StringIO()): return getattr(scheduler,algorithm)(*args)
    def test_rr_quantum_switch(self):
        s=Scheduler([Process('A',0,3,order=0),Process('B',0,2,order=1)],speed=0)
        self.run_silent(s,'rr',1)
        self.assertEqual([x[2] for x in s.timeline],['A','B','A','B','A'])
        self.assertEqual([(p.pid,p.completion) for p in s.processes],[('A',5),('B',4)])
    def test_rr_early_completion(self):
        s=Scheduler([Process('A',0,.5,order=0),Process('B',0,2,order=1)],speed=0)
        self.run_silent(s,'rr',2)
        self.assertEqual([x[2] for x in s.timeline],['A','B'])
        self.assertAlmostEqual(s.processes[1].completion,2.5)
    def test_priority_preempt_and_fcfs(self):
        s=Scheduler([Process('A',0,5,5,order=0),Process('B',1,1,1,order=1),Process('C',1,1,1,order=2)],speed=0)
        self.run_silent(s,'priority')
        self.assertEqual([x[2] for x in s.timeline],['A','B','C','A'])
        self.assertAlmostEqual(s.processes[1].first_start,1)
        self.assertAlmostEqual(s.processes[2].first_start,2)
        self.assertAlmostEqual(s.processes[0].completion,7)
    def test_idle_arrivals(self):
        s=Scheduler([Process('A',2,1,order=0)],speed=0)
        self.run_silent(s,'rr',2)
        self.assertAlmostEqual(s.processes[0].first_start,2)
        self.assertAlmostEqual(s.processes[0].completion,3)
    def test_invalid_quantum(self):
        with self.assertRaises(ValueError):
            self.run_silent(Scheduler([Process('A',0,1)],speed=0),'rr',0)
    def test_correct_metrics(self):
        s=Scheduler([Process('A',0,3,order=0),Process('B',0,2,order=1)],speed=0)
        avg=self.run_silent(s,'rr',1)
        self.assertEqual(avg,(2.,4.5,.5))
if __name__=='__main__': unittest.main(verbosity=2)
