import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { AdoptionUserRow } from './api'
import { UPLOAD_ONLY_TIP, userColumns } from './sections'

function row(upload_only: boolean | null): AdoptionUserRow {
  return {
    user_id: 'u1',
    username: 'ana',
    name: 'Ana',
    email: 'ana@example.com',
    registered: true,
    active_seconds: 3600,
    active_hours: 1,
    sessions: 1,
    prompts: 1,
    tokens: 1,
    connector_calls: 0,
    last_active: null,
    cost_usd: null,
    upload_only,
  }
}

describe('users by activity', () => {
  it('marks only a person whose numbers count uploads alone', () => {
    for (const [value, marked] of [
      [true, true],
      [false, false],
      [null, false],
    ] as const) {
      const shown = row(value)
      const person = userColumns([shown]).find((column) => column.id === 'person')!
      const { unmount } = render(<>{person.cell(shown, new Set())}</>)
      expect(screen.queryByRole('button', { name: UPLOAD_ONLY_TIP }) !== null).toBe(marked)
      expect(screen.getByRole('link').textContent).toContain('Ana')
      unmount()
    }
  })
})
