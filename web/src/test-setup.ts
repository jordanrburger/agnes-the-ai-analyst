import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// vitest runs without `globals`, so Testing Library never registers its own
// auto-cleanup — without this every render leaks into the next test's DOM and
// queries start finding two of everything.
afterEach(cleanup)
