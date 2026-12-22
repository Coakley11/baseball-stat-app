"""A database read gives way to a click that is already waiting; a write never does."""

from __future__ import annotations

import threading
import unittest
from unittest import mock

import live_draft_click_priority as cp
from streamlit.runtime.scriptrunner_utils.exceptions import RerunData, RerunException
from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequest, ScriptRequestType


class _Requests:
    def __init__(self, request):
        self.request = request
        self.calls = 0

    def on_scriptrunner_yield(self):
        self.calls += 1
        return self.request


def _run_in_script_thread(fn, name=cp.SCRIPT_THREAD_NAME):
    out = {}

    def target():
        try:
            fn()
            out["raised"] = None
        except BaseException as exc:  # noqa: BLE001
            out["raised"] = exc

    t = threading.Thread(target=target, name=name)
    t.start()
    t.join()
    return out["raised"]


class ClickPriorityTests(unittest.TestCase):
    def _ctx(self, request):
        return mock.patch("streamlit.runtime.scriptrunner.get_script_run_ctx",
                          return_value=mock.Mock(script_requests=_Requests(request)))

    def test_a_waiting_rerun_is_raised_at_a_read(self) -> None:
        data = RerunData()
        with self._ctx(ScriptRequest(ScriptRequestType.RERUN, data)):
            raised = _run_in_script_thread(cp.yield_to_pending_rerun)
        self.assertIsInstance(raised, RerunException)
        self.assertIs(raised.rerun_data, data)

    def test_nothing_is_raised_without_a_request_or_for_a_stop(self) -> None:
        for request in (None, ScriptRequest(ScriptRequestType.STOP)):
            with self._ctx(request):
                self.assertIsNone(_run_in_script_thread(cp.yield_to_pending_rerun))

    def test_other_threads_and_missing_context_are_left_alone(self) -> None:
        with self._ctx(ScriptRequest(ScriptRequestType.RERUN, RerunData())):
            self.assertIsNone(_run_in_script_thread(cp.yield_to_pending_rerun, name="worker"))
        with mock.patch("streamlit.runtime.scriptrunner.get_script_run_ctx", return_value=None):
            self.assertIsNone(_run_in_script_thread(cp.yield_to_pending_rerun))

    def test_the_store_yields_on_reads_only(self) -> None:
        import draft_room_supabase_store as srs

        calls = []
        with mock.patch("live_draft_click_priority.yield_to_pending_rerun", side_effect=lambda: calls.append(1)), \
                mock.patch("suite_storage_supabase._request", return_value=[]):
            srs._request("GET", srs._TABLE)
            srs._request("PATCH", srs._TABLE, json_body={})
        self.assertEqual(calls, [1])  # the read, not the write


if __name__ == "__main__":
    unittest.main()
