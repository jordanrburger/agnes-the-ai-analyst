### Internal

- Web unit tests run in two vitest projects: `.test.ts` and `gates/lib` tests under `node`, `.test.tsx` under `jsdom`, so pure-logic tests no longer pay jsdom setup.
