"""Keeps us from calling a job source faster than it allows.

Used by the Adzuna and Himalayas fetchers. This is about our calls to others.
The limit on visitors calling our own API is in api/limiter.py.
"""
import threading
import time


class TokenBucket:
    """Thread-safe token bucket for enforcing a real global request rate
    across multiple worker threads.

    Think of a bucket that slowly fills with tokens. Every request takes one
    out, and when the bucket is empty the request waits for the next token.

    All threads sharing one bucket instance are throttled together — three
    threads calling ``acquire()`` on a 1 req/sec bucket produce one request
    per second in aggregate, not three.

    Usage:
        _BUCKET = TokenBucket(rate=1.0)
        _BUCKET.acquire()
        requests.get(...)
    """

    def __init__(self, rate: float, capacity: float | None = None):
        """`rate` is how many tokens are added per second: 0.4 means one request
        every 2.5 seconds. `capacity` is the most the bucket holds, so how many
        requests may go out at once after a quiet time."""
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate = rate
        self.capacity = capacity if capacity is not None else max(1.0, rate)
        self.tokens = self.capacity
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, tokens: float = 1.0) -> None:
        """Wait until a request is allowed. Call it right before every request,
        retries included. Asking for more than `capacity` would wait forever."""
        while True:
            with self._lock:
                # Add the tokens that came in since the last call.
                now = time.monotonic()
                self.tokens = min(
                    self.capacity,
                    self.tokens + (now - self._last) * self.rate,
                )
                self._last = now
                if self.tokens >= tokens:
                    self.tokens -= tokens
                    return
                wait = (tokens - self.tokens) / self.rate
            # Sleep outside the lock, so other threads are not held up. Then try
            # again, because another thread may have taken the token.
            time.sleep(wait)
