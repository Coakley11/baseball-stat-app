"""The AMI helper never executes a second copy of the running app (QA 2026-12-22: a whole-app re-import stalled the server)."""

from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

import draft_ami_helpers as dah


def _app(defined: bool, file: str = "/srv/app/streamlit_app.py") -> types.ModuleType:
    mod = types.ModuleType("__main__")
    mod.__file__ = file
    if defined:
        for attr in dah._APP_ATTRS:
            setattr(mod, attr, lambda *a, **k: None)
    return mod


class RunningAppModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = dah._APP_MODULE
        dah._APP_MODULE = None
        self.addCleanup(lambda: setattr(dah, "_APP_MODULE", self._saved))

    def test_the_running_module_is_used_and_remembered(self) -> None:
        main = _app(True)
        with mock.patch.dict(sys.modules, {"__main__": main}):
            self.assertIs(dah._import_baseball_app(), main)
        self.assertIs(dah._APP_MODULE, main)

    def test_another_sessions_unfinished_run_uses_the_remembered_module_and_never_imports(self) -> None:
        earlier = _app(True)
        dah._APP_MODULE = earlier
        with mock.patch.dict(sys.modules, {"__main__": _app(False)}), \
                mock.patch("importlib.import_module", side_effect=AssertionError("second copy of the app")) as imp:
            self.assertIs(dah._import_baseball_app(), earlier)
        imp.assert_not_called()

    def test_inside_the_app_without_a_remembered_module_it_refuses_instead_of_importing(self) -> None:
        with mock.patch.dict(sys.modules, {"__main__": _app(False)}), \
                mock.patch("importlib.import_module", side_effect=AssertionError("second copy of the app")):
            with self.assertRaises(ImportError):
                dah._import_baseball_app()

    def test_outside_the_app_it_still_imports_by_name(self) -> None:
        fake = _app(True, file="/tools/other.py")
        with mock.patch.dict(sys.modules, {"__main__": _app(False, file="/tools/other.py")}), \
                mock.patch("importlib.import_module", return_value=fake) as imp:
            self.assertIs(dah._import_baseball_app(), fake)
        imp.assert_called_once_with("streamlit_app")


if __name__ == "__main__":
    unittest.main()
