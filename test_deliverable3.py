"""Regression tests for paging, interprocess synchronization, and the inherited modules."""
import unittest

from memory import Memory
from synchronization import producer_consumer


TRACE = [("P1", 0), ("P1", 1), ("P2", 0), ("P1", 0),
         ("P2", 1), ("P1", 0), ("P2", 0)]


class PagingTests(unittest.TestCase):
    def replay(self, policy):
        memory = Memory(3, policy)
        for pid in ("P1", "P2"):
            memory.allocate(pid, 3)
        return memory, [memory.access(*request) for request in TRACE]

    def test_demand_allocation_release_and_frame_reuse(self):
        memory = Memory(2)
        memory.allocate("A", 4)
        memory.allocate("B", 4)
        self.assertEqual(len(memory.free_frames), 2)
        a = memory.access("A", 3)
        b = memory.access("B", 0)
        self.assertEqual(memory.release("A"), 1)
        self.assertEqual(memory.processes["B"].resident, {0: b.frame})
        self.assertEqual(memory.access("B", 1).frame, a.frame)
        self.assertEqual(memory.evictions, 0)
        self.assertEqual(memory.release("B"), 2)
        self.assertEqual(len(memory.replacement_order), 0)
        self.assertEqual(len(memory.free_frames), 2)

    def test_fifo_hits_do_not_move_victims(self):
        memory, accesses = self.replay("fifo")
        self.assertEqual((memory.hits, memory.faults, memory.evictions), (2, 5, 2))
        self.assertEqual([x.victim for x in accesses if x.victim], [("P1", 0), ("P1", 1)])
        self.assertEqual([space.faults for space in memory.processes.values()], [3, 2])

    def test_lru_hits_refresh_victim_order(self):
        memory, accesses = self.replay("lru")
        self.assertEqual((memory.hits, memory.faults, memory.evictions), (3, 4, 1))
        self.assertEqual([x.victim for x in accesses if x.victim], [("P1", 1)])
        self.assertEqual([space.faults for space in memory.processes.values()], [2, 2])

    def test_lru_does_not_always_outperform_fifo(self):
        results = []
        for policy in ("fifo", "lru"):
            memory = Memory(3, policy)
            memory.allocate("A", 4)
            for page in (0, 1, 2, 0, 3, 1, 2):
                memory.access("A", page)
            results.append(memory.faults)
        self.assertEqual(results, [4, 6])

    def test_invalid_requests_leave_state_intact(self):
        memory = Memory(1, "lru")
        memory.allocate("A", 2)
        for action in (lambda: memory.allocate("A", 3), lambda: memory.access("B", 0),
                       lambda: memory.access("A", -1), lambda: memory.access("A", 2),
                       lambda: memory.release("B"), lambda: Memory(0)):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(memory.hits + memory.faults, 0)
        self.assertEqual(list(memory.free_frames), [0])

    def test_single_frame_cross_process_replacement(self):
        memory = Memory(1)
        memory.allocate("A", 1)
        memory.allocate("B", 1)
        memory.access("A", 0)
        self.assertEqual(memory.access("B", 0).victim, ("A", 0))
        self.assertEqual(memory.processes["A"].resident, {})
        self.assertEqual(memory.release("A"), 0)
        self.assertEqual(memory.processes["B"].resident, {0: 0})


class SynchronizationTests(unittest.TestCase):
    def test_full_buffer_demonstration(self):
        result = producer_consumer(show_full=True, verbose=False)
        self.assertTrue(result.verified)
        self.assertEqual(result.max_depth, 2)
        self.assertGreaterEqual(result.producer_waits, 1)
        self.assertEqual(len(result.outputs), 6)

    def test_single_slot_under_contention(self):
        result = producer_consumer(1, 3, 4, 120, verbose=False)
        self.assertTrue(result.verified)
        self.assertEqual((len(result.outputs), result.max_depth, result.final_depth), (360, 1, 0))

    def test_more_consumers_than_items(self):
        result = producer_consumer(8, 1, 4, 1, verbose=False)
        self.assertTrue(result.verified)
        self.assertEqual(result.outputs, (1,))

    def test_invalid_configuration(self):
        with self.assertRaises(ValueError):
            producer_consumer(capacity=0, verbose=False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
