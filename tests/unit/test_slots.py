"""Vagas: nunca mais de N ao mesmo tempo, mesmo com vários processos disparados juntos."""
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path

import review  # noqa: F401
from review import slots


def hold(folder: str, limit: int, log: str) -> None:
    slot = slots.acquire(Path(folder), limit, poll=0.05)
    with open(log, "a") as handle:
        handle.write(f"start {time.monotonic()}\n")
    time.sleep(0.4)
    with open(log, "a") as handle:
        handle.write(f"end {time.monotonic()}\n")
    slot.close()


class SlotsTest(unittest.TestCase):
    def test_never_more_than_limit(self):
        folder = tempfile.mkdtemp()
        log = Path(folder) / "log"
        procs = [multiprocessing.Process(target=hold, args=(folder, 2, str(log))) for _ in range(6)]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(20)
        events = sorted((float(t), kind) for kind, t in (line.split() for line in log.read_text().splitlines()))
        running = peak = 0
        for _, kind in events:
            running += 1 if kind == "start" else -1
            peak = max(peak, running)
        self.assertEqual(12, len(events))
        self.assertEqual(2, peak)

    def test_slot_released_when_process_dies(self):
        folder = Path(tempfile.mkdtemp())
        proc = multiprocessing.Process(target=lambda: (slots.try_slot(folder, 1), time.sleep(30)))
        proc.start()
        time.sleep(0.5)
        self.assertIsNone(slots.try_slot(folder, 1))
        proc.kill()
        proc.join()
        self.assertIsNotNone(slots.try_slot(folder, 1))

    def test_cancel_while_waiting(self):
        folder = Path(tempfile.mkdtemp())
        held = slots.try_slot(folder, 1)
        self.assertIsNotNone(held)
        started = time.monotonic()
        self.assertIsNone(slots.acquire(folder, 1, poll=0.05, cancelled=lambda: time.monotonic() - started > 0.3))
        self.assertEqual(1, slots.busy(folder, 1))


if __name__ == "__main__":
    unittest.main()
