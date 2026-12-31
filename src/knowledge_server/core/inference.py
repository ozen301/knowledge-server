"""Share one local model between ranked searches and cache refresh."""

import threading
from collections.abc import Callable, Generator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager

from knowledge_server.core.embeddings import Granite

# How soon a waiting caller notices a cancellation or an expired deadline.
_POLL_SECONDS = 0.05


class InferenceWorker:
    """Run one inference at a time on one thread, favoring searches over refresh.

    A native inference cannot be interrupted. Callers therefore wait outside
    the worker thread and can give up while it is busy. An abandoned inference
    occupies the worker until it ends, and its result is dropped.
    """

    def __init__(self, load: Callable[[], Granite]) -> None:
        """Prepare the worker without loading the model.

        Args:
            load: Loads the model on the worker thread at the first operation.
                If it raises, the next operation calls it again.
        """
        self._load = load
        self._model: Granite | None = None
        self._executor = ThreadPoolExecutor(1, thread_name_prefix="knowledge-model")
        self._searches = 0
        self._search_ended = threading.Condition()

    @contextmanager
    def searching(self) -> Generator[None]:
        """Keep refresh from starting a passage until this search has its results."""
        with self._search_ended:
            self._searches += 1
        try:
            yield
        finally:
            with self._search_ended:
                self._searches -= 1
                self._search_ended.notify_all()

    def run[T](
        self, operation: Callable[[Granite], T], checkpoint: Callable[[], None]
    ) -> T:
        """Queue an operation and return its result if it arrives in time.

        Args:
            operation: One inference, or a function that returns the model.
            checkpoint: Raises to stop waiting. The caller checks on its own
                thread before submitting, while waiting and before accepting
                the result. The worker thread checks before starting queued
                work in case the caller has stopped waiting.

        Returns:
            The operation's result.

        Raises:
            EmbeddingError: If the model cannot be loaded or inference fails.
        """
        checkpoint()
        future = self._executor.submit(self._call, operation, checkpoint)
        return self._result(future, checkpoint)

    def run_background[T](
        self, operation: Callable[[Granite], T], checkpoint: Callable[[], None]
    ) -> T:
        """Run a refresh operation once no search is using the model.

        The same checks as in run apply. The caller also checks while waiting
        for searches to finish. If a check fails during an operation, the
        caller waits for it to end so a stopped refresh leaves nothing running.
        """
        with self._search_ended:
            checkpoint()
            while self._searches:
                self._search_ended.wait(_POLL_SECONDS)
                checkpoint()
            # Submit under the lock, before another search can register.
            future = self._executor.submit(self._call, operation, checkpoint)
        try:
            return self._result(future, checkpoint)
        finally:
            if not future.cancel():
                wait((future,))

    def _call[T](
        self, operation: Callable[[Granite], T], checkpoint: Callable[[], None]
    ) -> T:
        # The caller may have given up since it last polled.
        checkpoint()
        if self._model is None:
            self._model = self._load()
        return operation(self._model)

    @staticmethod
    def _result[T](future: Future[T], checkpoint: Callable[[], None]) -> T:
        try:
            while True:
                done = wait((future,), _POLL_SECONDS).done
                checkpoint()
                if done:
                    return future.result()
        finally:
            # This removes a queued operation and has no effect on a running one.
            future.cancel()
