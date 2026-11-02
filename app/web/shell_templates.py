import os
from pathlib import Path

import jinja2
from fastapi.templating import Jinja2Templates

TEMPLATES_DIR = Path(__file__).parent / "templates"


def _template_directories() -> list[str]:
    from app.instance_config import get_value
    from app.plugins import extra_template_dirs

    try:
        extra = extra_template_dirs(get_value("plugins", "template_dirs", default=[]) or [])
    except Exception:
        extra = []
    return [str(TEMPLATES_DIR), *(str(d) for d in extra)]


templates = Jinja2Templates(directory=_template_directories())


class _SilentUndefined(jinja2.Undefined):
    def __str__(self):
        return ""

    def __iter__(self):
        return iter([])

    def __bool__(self):
        return False

    def __len__(self):
        return 0

    def __getattr__(self, name):
        return self

    def __getitem__(self, name):
        return self

    def __call__(self, *args, **kwargs):
        return self

    def __int__(self):
        return 0


templates.env.undefined = _SilentUndefined


def _is_debug() -> bool:
    return os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")
