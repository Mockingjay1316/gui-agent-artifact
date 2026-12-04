"""One monotonic deadline per exchange; HTTP timeouts never reset its budget."""
import asyncio
import time

import httpx

EXCHANGE_TIMEOUT_SECONDS = 170
DESKTOP_TIMEOUT_SECONDS = 90
TIMEOUT_HEADER = 'X-RTC-Timeout-Seconds'


def remaining(deadline=None, cap=None):
    seconds = deadline - time.monotonic() if deadline is not None else cap
    if cap is not None:
        seconds = min(seconds, cap)
    if seconds is not None and seconds <= 0:
        raise TimeoutError('Tool exchange budget exhausted')
    return seconds


def post_json(url, *, timeout, deadline=None, http=None, **kwargs):
    """Bound the complete model HTTP request, including reads of a slow body.

    A checker runs on the pipeline worker. Its temporary async client permits
    real wall-clock cancellation without leaving a worker to mutate run state.
    """
    async def send():
        seconds = remaining(deadline, timeout)
        async with asyncio.timeout(seconds):
            if http is None:
                async with httpx.AsyncClient(timeout=seconds) as client:
                    response = await client.post(url, timeout=seconds, **kwargs)
            else:
                response = await http.post(url, timeout=seconds, **kwargs)
            response.raise_for_status()
            return response.json()
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(send())
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        # asyncio.run() waits for its default executor during shutdown. A
        # cancelled DNS lookup must not make the pipeline wait past the deadline.
        # Closing this loop does not wait for that resolver-only worker; the
        # HTTP coroutine has already finished/cancelled and cannot resume checks.
        loop.close()
