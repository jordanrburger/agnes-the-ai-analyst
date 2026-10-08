"""The install guide must name the launcher `agnes init` actually creates.

`home_not_onboarded.html` tells the analyst to type one word to open their
workspace. That word is written by `cli/lib/shortcut.py`, which strips the
workspace folder name to lowercase alphanumerics. The page derived it with
Jinja's `| lower` instead — equivalent only while the folder name is already
alphanumeric, which holds for the brand-derived default but not for an
explicit `AGNES_WORKSPACE_DIR_NAME` override (that value is returned
verbatim). An operator setting "My Team AI" would be told to type
`my team ai` while the shortcut on disk is `myteamai`.

Since then the override is validated (`is_safe_workspace_dir_name`): a name with a
space or a parenthesis is no longer used, because the guide prints it unquoted in
shell commands. The launcher word of such a name still matters for a folder an
analyst picks in the CLI, so it is tested on the function both sides share.
"""

import pytest

from app.instance_config import get_workspace_dir_name, get_workspace_launcher_word
from cli.lib.shortcut import _launcher_word
from src.launcher_word import launcher_word

#: A folder the analyst picks in the CLI can be called anything, so the launcher word is derived from these on the
#: function both sides share. The SERVER no longer honours such a name as `workspace_dir` (see the last test): the
#: guide prints that name unquoted, where a space splits it and a parenthesis lets zsh run code.
MESSY_FOLDER_NAMES = ["My Team AI", "Team (Prod)", "My Team (Prod) v2.0"]


@pytest.mark.parametrize(
    "workspace_dir",
    [
        "AcmeIQ",  # brand-derived, already alphanumeric
        "TeamAI",
        "Agnes",
        "Acme-Data",  # hyphen
        "Data.Analyst",  # dot
        "ACME_2026",  # underscore
    ],
)
def test_page_names_the_shortcut_that_gets_installed(workspace_dir, monkeypatch):
    monkeypatch.setenv("AGNES_WORKSPACE_DIR_NAME", workspace_dir)

    assert get_workspace_launcher_word() == _launcher_word(workspace_dir)


@pytest.mark.parametrize("workspace_dir", MESSY_FOLDER_NAMES)
def test_a_messy_folder_gets_the_same_launcher_word_on_both_sides(workspace_dir):
    assert launcher_word(workspace_dir) == _launcher_word(workspace_dir)


@pytest.mark.parametrize("override", ["東京", "Účetnictví", "___", "Acme-Data", "My Team AI"])
def test_the_launcher_word_is_never_blank_whatever_the_override_says(override, monkeypatch):
    """The folder name and the launcher word come from the same string: an override the word cannot be derived
    from (all non-ASCII, only punctuation) would leave the guide with a blank command and `agnes init` with no
    launcher, so it is not accepted."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme")
    monkeypatch.setenv("AGNES_WORKSPACE_DIR_NAME", override)

    assert get_workspace_launcher_word() != ""


def test_launcher_word_is_shell_safe(monkeypatch):
    """Whatever the folder is called, the word must be typeable as a command."""
    monkeypatch.setenv("AGNES_WORKSPACE_DIR_NAME", "Acme-Data.Analyst_2026")

    for word in (get_workspace_launcher_word(), *(launcher_word(name) for name in MESSY_FOLDER_NAMES)):
        assert word.isalnum(), f"launcher word is not a bare command token: {word!r}"
        assert word == word.lower()


def test_folder_name_keeps_its_formatting(monkeypatch):
    """Sanitizing the *command* must not rewrite the folder the operator chose."""
    monkeypatch.setenv("AGNES_WORKSPACE_DIR_NAME", "Acme-Data.Analyst_2026")

    assert get_workspace_dir_name() == "Acme-Data.Analyst_2026"


@pytest.mark.parametrize("name", MESSY_FOLDER_NAMES)
def test_an_override_the_guides_unquoted_commands_cannot_carry_is_not_used(name, monkeypatch):
    """The guide prints the folder unquoted in `mkdir -p ~/<name>`, `cd ~/<name>` and a `yolo()` function for
    `~/.zshrc`. A space splits it, and a parenthesis is enough for zsh to run code (`.(e:cmd:)` is a glob
    qualifier), so such a name falls back to the one derived from the brand."""
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Acme")
    monkeypatch.setenv("AGNES_WORKSPACE_DIR_NAME", name)

    assert get_workspace_dir_name() == "Acme"


def test_default_install_is_not_told_to_type_the_cli_name(monkeypatch):
    """The stock instance is the case this got wrong the hardest.

    Brand "Agnes" derives workspace folder `Agnes`, whose launcher would
    shadow the `agnes` CLI — so the CLI installs `agnesai` instead (#783).
    The page used to say `agnes`, which does exist but runs the data CLI and
    prints its help instead of opening the workspace: a wrong instruction
    that looks like it worked.
    """
    monkeypatch.delenv("AGNES_WORKSPACE_DIR_NAME", raising=False)
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", "Agnes")

    assert get_workspace_launcher_word() == "agnesai"
