"""A user's click takes priority over background reads (QA 2026-12-22: a Pause click waited ~20 s).

Streamlit hands a click to the script as a rerun request and honours it at the script's next ``st.`` call. The Live Draft
page spends long stretches in sequential shared-room reads with no ``st.`` call, so a waiting click sat behind them. A
database READ calls ``yield_to_pending_rerun`` first: when a rerun is already requested it raises the same signal Streamlit
would have raised at the next ``st.`` call, so the click's run starts at once.

Reads only. A write is never interrupted, so a save in progress is never left half done, and the code that follows a read
runs only when no rerun was requested.
"""

from __future__ import annotations

import threading

SCRIPT_THREAD_NAME = "ScriptRunner.scriptThread"


def yield_to_pending_rerun() -> None:
    """Raise Streamlit's rerun signal when the page's script has a rerun request waiting. Never raises anything else."""
    try:
        if threading.current_thread().name != SCRIPT_THREAD_NAME:
            return  # fragment workers and other threads cannot service a script rerun
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx(suppress_warning=True)
        requests = getattr(ctx, "script_requests", None) if ctx is not None else None
        if requests is None:
            return
        request = requests.on_scriptrunner_yield()
        if request is None:
            return
        from streamlit.runtime.scriptrunner_utils.script_requests import ScriptRequestType

        if request.type != ScriptRequestType.RERUN:
            return
        from streamlit.runtime.scriptrunner_utils.exceptions import RerunException
    except Exception:
        return
    raise RerunException(request.rerun_data)
