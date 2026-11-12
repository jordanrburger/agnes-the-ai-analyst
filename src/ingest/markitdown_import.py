import importlib
import os
import sys
import threading
from types import ModuleType

DOTENV_SWITCH = "PYTHON_DOTENV_DISABLED"

_import_lock = threading.Lock()


def import_markitdown() -> ModuleType:
    with _import_lock:
        loaded = sys.modules.get("markitdown")
        if loaded is not None:
            return loaded
        previous = os.environ.pop(DOTENV_SWITCH, None)
        os.environ[DOTENV_SWITCH] = "1"
        try:
            return importlib.import_module("markitdown")
        finally:
            if previous is None:
                os.environ.pop(DOTENV_SWITCH, None)
            else:
                os.environ[DOTENV_SWITCH] = previous
