import logging
import math
import threading
import time
from collections import deque
from concurrent.futures import Future
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar, copy_context
from functools import partial

import anyio
from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    OpenAIError,
    RateLimitError,
    Timeout,
)

from mathutrice import settings
from mathutrice.production_signals import described

MODEL = settings.LLM_MODEL
LLMError = OpenAIError
PAUSES_BEFORE_RETRY = (1, 2)
CONNECT_TIMEOUT = 10

logger = logging.getLogger(__name__)
request_deadline = ContextVar("request_deadline", default=math.inf)

client = OpenAI(
    base_url=settings.LLM_BASE_URL,
    api_key=settings.LLM_API_KEY,
    max_retries=0,
)


class LLMTooSlow(LLMError):
    pass


def _seconds_left():
    seconds = request_deadline.get() - time.monotonic()

    if seconds <= 0:
        raise LLMTooSlow("the request reached its deadline")

    return seconds


class _Places:
    def __init__(self):
        self._lock = threading.Lock()
        self._waiting = deque()
        self._taken = 0

    @contextmanager
    def one(self):
        seconds = min(_seconds_left(), threading.TIMEOUT_MAX)
        turn = threading.Event()
        with self._lock:
            self._waiting.append(turn)
            self._call_next()
        if not turn.wait(seconds):
            with self._lock:
                if not turn.is_set():
                    self._waiting.remove(turn)
                    raise LLMTooSlow("no place before the deadline of the request")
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


def _within(seconds, work):
    result = Future()
    context = copy_context()

    def run():
        try:
            result.set_result(context.run(work))
        except BaseException as error:
            result.set_exception(error)

    threading.Thread(target=run, daemon=True).start()
    try:
        return result.result(seconds)
    except TimeoutError:
        raise LLMTooSlow(f"no complete answer in {seconds:.0f} s") from None


def _create(messages, **options):
    seconds = min(settings.LLM_CALL_TIMEOUT, _seconds_left())
    timeout = Timeout(seconds, connect=min(CONNECT_TIMEOUT, seconds))
    return _within(
        seconds,
        partial(
            client.chat.completions.create,
            model=MODEL,
            messages=messages,
            timeout=timeout,
            **options,
        ),
    )


def _pause_asked(error, default):
    response = getattr(error, "response", None)
    try:
        seconds = float(response.headers["retry-after"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return default
    return seconds if seconds >= 0 else default


def _retried(call):
    for default in PAUSES_BEFORE_RETRY:
        try:
            return call()
        except APITimeoutError:
            raise
        except (APIConnectionError, InternalServerError, RateLimitError) as error:
            pause = _pause_asked(error, default)
            if pause >= _seconds_left():
                raise
            logger.warning(f"LLM call retried in {pause:g} s: {described(error)}")
            time.sleep(pause)
    return call()


def complete(prompt):
    def call():
        with _places.one():
            return _create([{"role": "user", "content": prompt}])

    response = _retried(call)
    if not response.choices or not response.choices[0].message.content:
        raise ValueError("Le LLM a renvoyé une réponse vide.")
    return response.choices[0].message.content


def _next_event(events):
    seconds = min(_seconds_left(), threading.TIMEOUT_MAX)
    return _within(seconds, partial(next, events, None))


def stream(messages):
    def call():
        with ExitStack() as opened:
            opened.enter_context(_places.one())
            events = _create(messages, stream=True)
            opened.callback(events.close)
            return opened.pop_all(), events

    opened, events = _retried(call)
    with opened:
        while (event := _next_event(events)) is not None:
            if event.choices and event.choices[0].delta.content:
                yield event.choices[0].delta.content


async def start_the_request_deadline():
    request_deadline.set(time.monotonic() + settings.LLM_REQUEST_DEADLINE)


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
