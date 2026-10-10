### Fixed

- Web chat tool cards no longer show token, cookie, API-key, secret and signature header values (for example `Authorization`, `Set-Cookie`, `X-Order-Token`) in clear text. The values are masked in tool arguments, tool results, the expanded "show all" view, the code-block copy button, the approval card and the copied transcript. Masking is display-only: what the agent sees and what is stored are unchanged.
