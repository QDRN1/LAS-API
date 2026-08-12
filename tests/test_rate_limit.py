from las_usage.rate_limit import AsyncTokenBucket


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    async def sleep(self, delay):
        self.now += delay


async def test_acquires_are_evenly_spaced():
    clock = FakeClock()
    bucket = AsyncTokenBucket(2.0, clock=clock, sleep=clock.sleep)
    times = []
    for _ in range(10):
        await bucket.acquire()
        times.append(clock.now)
    deltas = [b - a for a, b in zip(times, times[1:])]
    assert all(delta >= 0.5 - 1e-6 for delta in deltas)


async def test_no_burst_after_idle_period():
    clock = FakeClock()
    bucket = AsyncTokenBucket(2.0, clock=clock, sleep=clock.sleep)
    await bucket.acquire()
    clock.now += 60.0  # long idle: tokens must cap at capacity=1, not accumulate
    await bucket.acquire()
    first_after_idle = clock.now
    await bucket.acquire()
    assert clock.now - first_after_idle >= 0.5 - 1e-6


async def test_rate_below_target():
    clock = FakeClock()
    bucket = AsyncTokenBucket(1.8, clock=clock, sleep=clock.sleep)
    n = 100
    for _ in range(n):
        await bucket.acquire()
    # n acquires in elapsed time => observed rate must stay under the cap
    assert (n - 1) / clock.now <= 1.8 + 1e-6
