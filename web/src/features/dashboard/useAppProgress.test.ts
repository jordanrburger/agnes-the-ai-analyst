import { describe, expect, it } from 'vitest'
import { chaseMessage, ownerOf, type AppProgress } from './useAppProgress'

const progress = {
  app: 'fin',
  report: 'close',
  period: '2026-11',
  total: 2,
  unit: 'companies',
  counts: { done: 1, ready: 0, open: 0, blocked: 1 },
  labels: {},
  items: [
    { entity: 'ACME-CZ', state: 'blocked', owner: { name: 'Ada Owner', email: 'ada@example.com' } },
    { entity: 'ACME-DE', state: 'done' },
  ],
} as AppProgress

describe('owners from the app', () => {
  it('finds the company owner the app reports, and nobody when it reports none', () => {
    expect(ownerOf(progress, 'ACME-CZ')?.name).toBe('Ada Owner')
    expect(ownerOf(progress, 'ACME-DE')).toBeNull()
    expect(ownerOf(null, 'ACME-CZ')).toBeNull()
  })

  it('drafts a short nudge by first name', () => {
    expect(
      chaseMessage(
        { name: 'Ada Owner', email: null },
        'Acme CZ',
        'Payables don’t agree',
        'The ledger is off.',
      ),
    ).toBe(
      'Hi Ada, Acme CZ is blocking the close. The ledger is off. Could you fix it at the source, or tell me who can?',
    )
  })
})
