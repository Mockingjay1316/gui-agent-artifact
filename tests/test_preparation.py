"""Preparation limits/staggering/cancellation are independent of the agent budget."""
import runpy
from pathlib import Path
import threading
import time

import pytest

from gui_sentinel.x86 import PreparationSlots


def test_two_preparations_overlap_and_third_waits_for_release():
    slots = PreparationSlots(2, 0)
    cancel = threading.Event()
    release = threading.Event()
    entered = []
    condition = threading.Condition()

    def work():
        assert slots.acquire(cancel)
        with condition:
            entered.append(threading.current_thread().name)
            condition.notify_all()
        release.wait(2)
        slots.release()

    threads = [threading.Thread(target=work) for _ in range(3)]
    for thread in threads: thread.start()
    with condition:
        assert condition.wait_for(lambda: len(entered) == 2, timeout=2)
    time.sleep(.05)
    assert len(entered) == 2
    release.set()
    for thread in threads: thread.join(2)
    assert len(entered) == 3 and not any(t.is_alive() for t in threads)


def test_staggered_starts_still_hold_multiple_preparation_slots():
    slots = PreparationSlots(3, .04)
    cancel = threading.Event()
    starts = []
    for _ in range(3):
        assert slots.acquire(cancel)
        starts.append(time.monotonic())
    assert all(b - a >= .035 for a, b in zip(starts, starts[1:]))
    for _ in range(3): slots.release()


def test_cancel_waiting_for_capacity_does_not_leak_slot():
    slots = PreparationSlots(1, 0); cancel = threading.Event()
    assert slots.acquire(cancel)
    result = []
    thread = threading.Thread(target=lambda: result.append(slots.acquire(cancel)))
    thread.start(); cancel.set(); thread.join(1)
    assert result == [False]
    slots.release()
    assert slots.acquire(threading.Event())
    slots.release()


def test_cancel_during_stagger_returns_reserved_capacity():
    slots = PreparationSlots(2, .15)
    assert slots.acquire(threading.Event())
    cancel = threading.Event(); result = []
    thread = threading.Thread(target=lambda: result.append(slots.acquire(cancel)))
    thread.start(); time.sleep(.02); cancel.set(); thread.join(1)
    assert result == [False]
    slots.release()
    # Both slots remain usable; cancelled starts do not reserve another interval.
    assert slots.acquire(threading.Event())
    assert slots.acquire(threading.Event())
    slots.release(); slots.release()


@pytest.mark.parametrize('limit,interval', [(0, 0), (-1, 0), (2, -1), (2, float('nan')), (2, float('inf'))])
def test_invalid_preparation_configuration_is_rejected(limit, interval):
    with pytest.raises(ValueError): PreparationSlots(limit, interval)


def test_batch_uses_controller_limit_and_rejects_silent_stalls():
    select = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/batch_common.py'))['preparation_limit']
    health = {'max_concurrent_runs': 20, 'max_concurrent_preparations': 4}
    assert select(20, None, health) == 4
    assert select(20, 2, health) == 2
    for run_limit, cap in [(0, None), (19, None), (20, 0), (20, -1), (20, 5)]:
        with pytest.raises(ValueError): select(run_limit, cap, health)
