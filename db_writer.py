"""Background thread: sync state batches to Neon."""
import logging
import queue
import threading

logger = logging.getLogger(__name__)


class StateBatchDbWriter(threading.Thread):
    """Consumes state sync jobs on a dedicated thread."""

    def __init__(self, sync_state_fn):
        super().__init__(name="db-writer", daemon=False)
        self._queue = queue.Queue()
        self._sync_state = sync_state_fn
        self.errors = []
        self.inserted_count = 0
        self.marked_not_for_sale_count = 0
        self.batches_done = 0

    def enqueue_state(self, state_abbr: str, state_name: str, rows: list, fetched_urls: list):
        self._queue.put((state_abbr, state_name, rows, fetched_urls))

    def shutdown(self):
        self._queue.put(None)

    def run(self):
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    break
                state_abbr, state_name, rows, fetched_urls = item
                logger.info(
                    "DB writer: syncing %s (%s) — %s detail rows, %s fetched URLs",
                    state_name,
                    state_abbr,
                    len(rows),
                    len(fetched_urls),
                )
                inserted, marked = self._sync_state(state_abbr, rows, fetched_urls)
                self.inserted_count += inserted
                self.marked_not_for_sale_count += marked
                self.batches_done += 1
                logger.info(
                    "DB writer: %s done — inserted %s, marked not for sale %s",
                    state_name,
                    inserted,
                    marked,
                )
            except Exception as exc:
                state_name = item[1] if item else "?"
                logger.exception("DB writer failed for %s: %s", state_name, exc)
                self.errors.append((state_name, exc))
            finally:
                self._queue.task_done()
