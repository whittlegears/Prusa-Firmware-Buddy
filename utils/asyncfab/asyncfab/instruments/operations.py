"""Run one long machine job at a time in the background.

Probing and calibration take longer than MCP clients wait for an answer.
"""

import threading
import time

from asyncfab.errors import InstrumentBusy, InstrumentError


class Cancelled(Exception):
    pass


class Operation:

    def __init__(self, name: str, hint: str):
        self.name = name
        self.hint = hint
        self.state = "running"
        # A driver that cannot know the outcome sets this to "ended".
        self.final_state = "succeeded"
        self.step = "starting"
        self.result = None
        self.error: str | None = None
        self.warning: str | None = None
        self.cancel_requested = threading.Event()
        self.done = threading.Event()
        self._started = time.monotonic()
        self._ended: float | None = None

    def begin_step(self, description: str) -> None:
        if self.cancel_requested.is_set():
            raise Cancelled
        self.step = description

    def run(self, work) -> None:
        try:
            self.result = work(self)
            self.state = self.final_state
        except Cancelled:
            self.state = "cancelled"
        except InstrumentError as e:
            self.state, self.error = "failed", str(e)
        except Exception as e:  # keep the reason, this thread has no caller
            self.state, self.error = "failed", f"{type(e).__name__}: {e}"
        finally:
            self._ended = time.monotonic()
            self.done.set()

    def describe(self) -> dict:
        info = {
            "operation": self.name,
            "state": self.state,
            "step": self.step,
            "seconds":
            round((self._ended or time.monotonic()) - self._started),
        }
        if self.state == "running":
            info["what_to_do"] = self.hint
            if self.cancel_requested.is_set():
                info["cancelling"] = True
        for key in ("result", "error", "warning"):
            if getattr(self, key) is not None:
                info[key] = getattr(self, key)
        return info


class OperationManager:

    def __init__(self):
        self.current: Operation | None = None
        self._lock = threading.Lock()

    def require_none_running(self) -> None:
        if self.current and not self.current.done.is_set():
            raise InstrumentBusy(
                f"'{self.current.name}' is still running (step: "
                f"{self.current.step}). Use get_operation_status.")

    def start(self, name: str, hint: str, check, work) -> Operation:
        """Start `work(operation)` if nothing runs and `check()` passes."""
        with self._lock:
            self.require_none_running()
            check()
            operation = self.current = Operation(name, hint)
        threading.Thread(target=operation.run, args=(work, ),
                         daemon=True).start()
        return operation
