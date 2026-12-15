import math
import threading
from collections import deque
from contextlib import closing, contextmanager
from functools import partial

import anyio
from openai import OpenAI

from mathutrice import settings

MODEL = settings.LLM_MODEL

client = OpenAI(
    base_url=settings.LLM_BASE_URL,
    api_key=settings.LLM_API_KEY,
)


class _Places:
    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = deque()
        self._taken = 0

    @contextmanager
    def one(self):
        turn = threading.Event()
        with self._lock:
            self._waiting.append(turn)
            self._call_next()
        turn.wait()
        try:
            yield
        finally:
            with self._lock:
                self._taken -= 1
                self._call_next()

    def _call_next(self):
        while self._waiting and self._taken < settings.LLM_MAX_PARALLEL_CALLS:
            self._taken += 1
            self._waiting.popleft().set()


_places = _Places()


def complete(prompt):
    with _places.one():
        response = client.chat.completions.create(
            model=MODEL, messages=[{"role": "user", "content": prompt}]
        )
    return response.choices[0].message.content


def stream(messages):
    with _places.one():
        events = client.chat.completions.create(
            model=MODEL, messages=messages, stream=True
        )
        with closing(events):
            for event in events:
                if event.choices and event.choices[0].delta.content:
                    yield event.choices[0].delta.content


async def in_a_thread(work, *args, **options):
    return await anyio.to_thread.run_sync(
        partial(work, *args, **options), limiter=anyio.CapacityLimiter(math.inf)
    )


async def each_in_a_thread(chunks):
    try:
        while (chunk := await in_a_thread(next, chunks, None)) is not None:
            yield chunk
    finally:
        chunks.close()
