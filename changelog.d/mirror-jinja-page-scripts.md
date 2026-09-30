### Internal

- `web/mirrors.json` now lists the page scripts only a Jinja twin loads (`filter_toolbar.js`, `admin_store_lint.js`) under `heads.jinja`, so editing one hands the author the frontend-mirror notice; `tests/test_frontend_mirrors.py` fails when a mirrored template loads a script the registry does not name.
