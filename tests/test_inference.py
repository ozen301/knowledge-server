"""Checks for the inference slot that searches and cache refresh share."""

import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fake_granite import FakeGranite, observe_submissions

from knowledge_server.core.embedding_inputs import EmbeddingError
from knowledge_server.core.embeddings import Granite
from knowledge_server.core.inference import InferenceWorker


class _Cancelled(Exception):
    pass


def _proceed() -> None:
    pass


def _until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.005)


class _Blocked:
    """An inference that runs until the test releases it."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def __call__(self, model: Granite) -> str:
        self.entered.set()
        assert self.release.wait(5)
        return "late"


@pytest.fixture
def threads() -> Iterator[ThreadPoolExecutor]:
    """Provide caller threads that end with the test."""
    with ThreadPoolExecutor(4) as executor:
        yield executor


def test_failed_load_is_retried() -> None:
    """A model restored on disk works without a restart and loads only once."""
    model = FakeGranite()
    attempts: list[Granite | None] = [None, model]

    def load() -> Granite:
        loaded = attempts.pop(0)
        if loaded is None:
            raise EmbeddingError("missing")
        return loaded

    worker = InferenceWorker(load)
    with pytest.raises(EmbeddingError):
        worker.run(lambda loaded: loaded, _proceed)
    assert worker.run(lambda loaded: loaded, _proceed) is model
    assert worker.run(lambda loaded: loaded, _proceed) is model


def test_cancelled_caller_leaves_no_queued_work(
    threads: ThreadPoolExecutor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remove queued work on cancellation while another inference is running."""
    worker = InferenceWorker(FakeGranite)
    active = _Blocked()
    cancelled = threading.Event()
    ran: list[str] = []

    def checkpoint() -> None:
        if cancelled.is_set():
            raise _Cancelled

    first = threads.submit(worker.run, active, _proceed)
    assert active.entered.wait(5)
    submitted = observe_submissions(monkeypatch, worker)
    second = threads.submit(worker.run, lambda _: ran.append("queued"), checkpoint)
    queued = submitted.get(timeout=5)
    cancelled.set()
    with pytest.raises(_Cancelled):
        second.result(5)
    assert queued.cancelled()
    active.release.set()
    assert first.result(5) == "late"
    worker.run(lambda _: ran.append("next"), _proceed)
    assert ran == ["next"]


def test_cancelled_work_does_not_start_before_the_caller_notices(
    threads: ThreadPoolExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip queued work whose turn comes just after its cancellation."""
    worker = InferenceWorker(FakeGranite)
    active = _Blocked()
    cancelled = threading.Event()
    resume = threading.Event()
    ran: list[str] = []

    def checkpoint() -> None:
        if cancelled.is_set():
            raise _Cancelled

    first = threads.submit(worker.run, active, _proceed)
    assert active.entered.wait(5)
    submitted = observe_submissions(monkeypatch, worker, resume)
    second = threads.submit(worker.run, lambda _: ran.append("queued"), checkpoint)
    queued = submitted.get(timeout=5)
    cancelled.set()
    active.release.set()
    # Let the worker finish before the caller can cancel the future.
    assert isinstance(queued.exception(5), _Cancelled)
    resume.set()
    with pytest.raises(_Cancelled):
        second.result(5)
    assert first.result(5) == "late"
    worker.run(lambda _: ran.append("next"), _proceed)
    assert ran == ["next"]


def test_stopped_refresh_waits_for_its_active_inference(
    threads: ThreadPoolExecutor,
) -> None:
    """A refresh ends only when the model has stopped working for it."""
    worker = InferenceWorker(FakeGranite)
    active = _Blocked()
    stopped = threading.Event()

    def checkpoint() -> None:
        if stopped.is_set():
            raise _Cancelled

    refresh = threads.submit(worker.run_background, active, checkpoint)
    assert active.entered.wait(5)
    stopped.set()
    with pytest.raises(TimeoutError):
        refresh.result(0.2)
    active.release.set()
    with pytest.raises(_Cancelled):
        refresh.result(5)


def test_abandoned_inference_holds_the_slot(threads: ThreadPoolExecutor) -> None:
    """Drop a late result, but start nothing else until its inference ends."""
    worker = InferenceWorker(FakeGranite)
    active = _Blocked()
    expired = threading.Event()

    def checkpoint() -> None:
        if expired.is_set():
            raise _Cancelled

    first = threads.submit(worker.run, active, checkpoint)
    assert active.entered.wait(5)
    expired.set()
    with pytest.raises(_Cancelled):
        first.result(5)
    started = threading.Event()
    second = threads.submit(worker.run, lambda _: started.set(), _proceed)
    assert not started.wait(0.2)
    active.release.set()
    second.result(5)
    assert started.is_set()


def test_result_after_expiry_is_dropped() -> None:
    """A result that arrives with the expired budget cannot be used."""
    worker = InferenceWorker(FakeGranite)
    expired = False

    def checkpoint() -> None:
        if expired:
            raise _Cancelled

    def infer(model: Granite) -> str:
        nonlocal expired
        expired = True
        return "late"

    with pytest.raises(_Cancelled):
        worker.run(infer, checkpoint)


def test_refresh_yields_to_a_whole_search(
    threads: ThreadPoolExecutor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finish the active passage, then wait until the search has all its results."""
    worker = InferenceWorker(FakeGranite)
    order: list[str] = []
    active = _Blocked()
    first = threads.submit(worker.run_background, active, _proceed)
    assert active.entered.wait(5)

    waiting = threading.Event()
    wait = worker._search_ended.wait

    def wait_for_search(timeout: float | None = None) -> bool:
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(worker._search_ended, "wait", wait_for_search)

    def search() -> None:
        with worker.searching():
            searching.set()
            worker.run(lambda _: order.append("query 1"), _proceed)
            second_passage.set()
            assert waiting.wait(5)
            worker.run(lambda _: order.append("query 2"), _proceed)

    def refresh() -> None:
        assert second_passage.wait(5)
        worker.run_background(lambda _: order.append("passage"), _proceed)

    searching = threading.Event()
    second_passage = threading.Event()
    searcher = threads.submit(search)
    refresher = threads.submit(refresh)
    assert searching.wait(5)
    active.release.set()
    first.result(5)
    searcher.result(5)
    refresher.result(5)
    assert order == ["query 1", "query 2", "passage"]


def test_waiting_refresh_can_be_stopped(threads: ThreadPoolExecutor) -> None:
    """Stop a refresh that is still waiting for searches to finish."""
    worker = InferenceWorker(FakeGranite)
    stopped = threading.Event()
    waiting = threading.Event()

    def checkpoint() -> None:
        waiting.set()
        if stopped.is_set():
            raise _Cancelled

    with worker.searching():
        refresh = threads.submit(worker.run_background, lambda _: None, checkpoint)
        assert waiting.wait(5)
        stopped.set()
        with pytest.raises(_Cancelled):
            refresh.result(5)
    _until(lambda: worker.run(lambda _: True, _proceed))
