import importlib
import os
import sys
import threading
import warnings
from types import ModuleType

DOTENV_SWITCH = "PYTHON_DOTENV_DISABLED"

_import_lock = threading.Lock()

_QUIET_WARNINGS = (
    (RuntimeWarning, r"pydub\.utils"),
    (UserWarning, r"openpyxl\..*"),
)


def import_markitdown() -> ModuleType:
    with _import_lock:
        loaded = sys.modules.get("markitdown")
        if loaded is not None:
            return loaded
        for category, module in _QUIET_WARNINGS:
            warnings.filterwarnings("ignore", category=category, module=module)
        previous = os.environ.pop(DOTENV_SWITCH, None)
        os.environ[DOTENV_SWITCH] = "1"
        try:
            return importlib.import_module("markitdown")
        finally:
            if previous is None:
                os.environ.pop(DOTENV_SWITCH, None)
            else:
                os.environ[DOTENV_SWITCH] = previous
