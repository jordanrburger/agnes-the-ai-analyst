### Fixed

- **A chart or picture that the agent builds as SVG no longer fails the sandbox egress check.** The bundled `pre_tool_use.py` hook read the SVG namespace URLs `http://www.w3.org/2000/svg` and `http://www.w3.org/1999/xlink` in a Python script as a request to `www.w3.org`. It refused the command, and the agent rewrote the script without the URL. `www.w3.org` is now in `ALLOWED_HOSTS` of the hook. The hook is an advisory layer, so the enforced egress policy of an instance does not change.
