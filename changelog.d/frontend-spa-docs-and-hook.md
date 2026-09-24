### Internal
- Documented the React SPA page recipe in `docs/frontend-spa.md` — the shell, the server-owned route list, the permanent `/_legacy` twin, and the steps for adding or flipping a page — with matching sync-map rows and a frontend-toolchain note in `CONTRIBUTING.md`.
- The post-edit quality hook now runs eslint `--fix` and prettier on edited TypeScript under `web/` (typecheck advisory, as mypy is for Python); on a checkout where the toolchain is not installed it prints a one-line install hint instead of failing the edit, and it never touches the two generated files.
