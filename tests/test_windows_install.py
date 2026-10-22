from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

from cli.lib import windows_install as wi

_USER = "C:\\Users\\analyst"
_LOCAL = _USER + "\\AppData\\Local"
_ROAMING = _USER + "\\AppData\\Roaming"
_FAMILY = "Claude_pzs8sxrjxfjjc"
_LOCALCACHE = _LOCAL + "\\Packages\\" + _FAMILY + "\\LocalCache"
_TOOL_VENV = "\\uv\\tools\\agnes-the-ai-analyst"


def test_agnes_uv_dirs_live_in_the_profile_outside_appdata():
    env = wi.agnes_uv_env(_USER)
    assert env == {
        "UV_TOOL_DIR": _USER + "\\.agnes\\uv\\tools",
        "UV_TOOL_BIN_DIR": _USER + "\\.local\\bin",
        "UV_PYTHON_INSTALL_DIR": _USER + "\\.agnes\\uv\\python",
    }
    assert not any(wi.path_is_within(path, _USER + "\\AppData") for path in env.values())


@pytest.mark.parametrize(
    ("path", "family"),
    [
        (_LOCALCACHE + "\\Roaming" + _TOOL_VENV, _FAMILY),
        (_LOCAL + "\\Packages\\" + _FAMILY + "\\localcache\\local\\uv\\python", _FAMILY),
        (_ROAMING + _TOOL_VENV, None),
        (_LOCAL + "\\Packages\\" + _FAMILY + "\\Settings\\settings.dat", None),
        (_USER + "\\.agnes\\uv\\tools\\agnes-the-ai-analyst", None),
        ("", None),
    ],
)
def test_package_family_only_for_a_package_private_folder(path, family):
    assert wi.package_family(path, _LOCAL) == family


def test_unredirected_path_maps_the_private_folder_back_to_appdata():
    assert (
        wi.unredirected_path(_LOCALCACHE + "\\Roaming" + _TOOL_VENV, local_appdata=_LOCAL, appdata=_ROAMING)
        == _ROAMING + _TOOL_VENV
    )
    assert wi.unredirected_path(_ROAMING + _TOOL_VENV, local_appdata=_LOCAL, appdata=_ROAMING) is None


@pytest.mark.parametrize(
    ("prefix", "base_prefix", "physical", "family"),
    [
        (_LOCALCACHE + "\\Roaming" + _TOOL_VENV, "C:\\Python312", {}, _FAMILY),
        (
            _ROAMING + _TOOL_VENV,
            "C:\\Python312",
            {_ROAMING + _TOOL_VENV: _LOCALCACHE + "\\Roaming" + _TOOL_VENV},
            _FAMILY,
        ),
        (
            _USER + "\\.agnes" + _TOOL_VENV,
            _ROAMING + "\\uv\\python\\cpython-3.12",
            {_ROAMING + "\\uv\\python\\cpython-3.12": _LOCALCACHE + "\\Roaming\\uv\\python\\cpython-3.12"},
            _FAMILY,
        ),
        (_ROAMING + _TOOL_VENV, _ROAMING + "\\uv\\python\\cpython-3.12", {}, None),
        (_USER + "\\.agnes" + _TOOL_VENV, _USER + "\\.agnes\\uv\\python\\cpython-3.12", {}, None),
    ],
)
def test_container_only_family_checks_the_venv_and_its_interpreter(prefix, base_prefix, physical, family):
    found = wi.container_only_family(
        prefix, base_prefix, local_appdata=_LOCAL, realpath=lambda path: physical.get(path, path)
    )
    assert found == family


def test_install_problem_names_the_package_and_the_powershell_fix(monkeypatch):
    monkeypatch.setattr(wi.sys, "platform", "win32")
    monkeypatch.setattr(wi.sys, "prefix", _LOCALCACHE + "\\Roaming" + _TOOL_VENV)
    monkeypatch.setattr(wi.sys, "base_prefix", "C:\\Python312")
    monkeypatch.setenv("LOCALAPPDATA", _LOCAL)
    problem = wi.install_problem("https://agnes.example.com/")
    assert problem is not None
    assert _FAMILY in problem
    assert "curl.exe -fsSL --max-redirs 0 -OJ https://agnes.example.com/cli/download" in problem
    assert '$env:UV_TOOL_DIR = "$env:USERPROFILE\\.agnes\\uv\\tools"' in problem
    assert '$env:UV_TOOL_BIN_DIR = "$env:USERPROFILE\\.local\\bin"' in problem
    assert '$env:UV_PYTHON_INSTALL_DIR = "$env:USERPROFILE\\.agnes\\uv\\python"' in problem


def test_install_problem_is_silent_off_windows_and_for_a_visible_install(monkeypatch):
    monkeypatch.setattr(wi.sys, "prefix", _LOCALCACHE + "\\Roaming" + _TOOL_VENV)
    monkeypatch.setenv("LOCALAPPDATA", _LOCAL)
    monkeypatch.setattr(wi.sys, "platform", "darwin")
    assert wi.install_problem("https://agnes.example.com") is None
    monkeypatch.setattr(wi.sys, "platform", "win32")
    monkeypatch.setattr(wi.sys, "prefix", _USER + "\\.agnes" + _TOOL_VENV)
    monkeypatch.setattr(wi.sys, "base_prefix", "C:\\Python312")
    assert wi.install_problem("https://agnes.example.com") is None


_EXPORT = re.compile(r'export (UV_[A-Z_]+)="(\$USERPROFILE[^"]*)"')


def _exports(text: str) -> dict[str, str]:
    return dict(_EXPORT.findall(text))


def _install_sh() -> str:
    from app.api.cli_artifacts import cli_install_script

    response = asyncio.run(cli_install_script(SimpleNamespace(base_url="https://agnes.example.com/")))
    return response if isinstance(response, str) else response.body.decode()


def _setup_prompt() -> str:
    from app.web.setup_instructions import resolve_lines

    return "\n".join(resolve_lines("agnes.whl"))


@pytest.mark.parametrize("render", [_setup_prompt, _install_sh])
def test_installers_use_the_dirs_self_upgrade_recognises(render):
    assert _exports(render()) == wi.agnes_uv_env("$USERPROFILE")
