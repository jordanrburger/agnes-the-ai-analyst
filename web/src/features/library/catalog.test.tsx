import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CatalogAction, catalogGroups, catalogOrder, whatItDoes } from './catalog'
import type { ColumnContext } from './columns'
import { entry, SECTION } from './fixtures'

const at = (key: string, page = {}, rest = {}) =>
  entry(`${key}-${Math.random()}`, page, { section: { ...SECTION, key }, ...rest })

const ctx = () =>
  ({ onToggleAgents: vi.fn(), onDetails: vi.fn() }) as unknown as ColumnContext & {
    onToggleAgents: ReturnType<typeof vi.fn>
    onDetails: ReturnType<typeof vi.fn>
  }

describe('Plugins catalog', () => {
  it('lists skills flat, official ones first, and never reorders a row when it is added', () => {
    const org = at('skill', { trust_level: 'org' }, { name: 'zeta' })
    const team = at('skill', { ownership: 'shared_with_me' }, { name: 'alpha' })
    const mine = at('skill', { ownership: 'mine' }, { name: 'beta' })
    expect(catalogGroups('skills', [mine, team, org])).toBeUndefined()
    expect(catalogOrder([mine, team, org]).map((e) => e.name)).toEqual(['zeta', 'alpha', 'beta'])
    const added = { ...team, page: { ...team.page, stack_state: 'in_stack' } }
    expect(catalogOrder([mine, added, org]).map((e) => e.name)).toEqual(['zeta', 'alpha', 'beta'])
  })

  it('lists every kind in one list: sign-in first, then skills, plugins, other connections', () => {
    const waiting = at(
      'mcp_source',
      {},
      { connection: { scope: 'per_user', state: 'sign_in_needed' } },
    )
    const shared = at('mcp_source', {}, { connection: { scope: 'shared', state: null } })
    const groups = catalogGroups(null, [shared, at('plugin'), waiting, at('skill')])
    expect(groups?.map((g) => g.label)).toEqual([
      'Needs your sign-in',
      'Skills',
      'Plugins',
      'Connections',
    ])
    expect(catalogGroups(null, [at('skill'), at('skill')])).toBeUndefined()
    expect(catalogGroups('connections', [shared, waiting])?.map((g) => g.key)).toEqual([
      'signin',
      'ready',
    ])
  })

  it('offers Add, then Added, and says Always on for a required item', async () => {
    const c = ctx()
    const off = at('skill', { stack_state: 'available' }, { name: 'sql-reviewer' })
    const { rerender } = render(<CatalogAction entry={off} ctx={c} />)
    await userEvent.click(screen.getByRole('button', { name: 'Add SQL reviewer to your agents' }))
    expect(c.onToggleAgents).toHaveBeenCalledWith(off, true)
    const on = {
      ...off,
      page: { ...off.page, stack_state: 'in_stack' },
      access: { actions: { remove: { available: true, reason: null, label: 'Remove' } } },
    }
    rerender(<CatalogAction entry={on} ctx={c} />)
    expect(
      screen.getByRole('button', { name: 'Remove SQL reviewer from your agents' }),
    ).toHaveTextContent('Added')
    const required = { ...on, page: { ...on.page, stack_locked: true } }
    rerender(<CatalogAction entry={required} ctx={c} />)
    expect(screen.getByText('Always on')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('opens the sign-in panel from Sign in or Reconnect, and shows Connected for a shared one', async () => {
    const c = ctx()
    const expired = at(
      'mcp_source',
      {},
      { name: 'Notion', connection: { scope: 'per_user', state: 'expired' } },
    )
    const { rerender } = render(<CatalogAction entry={expired} ctx={c} />)
    await userEvent.click(screen.getByRole('button', { name: 'Reconnect Notion' }))
    expect(c.onDetails).toHaveBeenCalledWith(expired)
    rerender(
      <CatalogAction
        entry={at('mcp_source', {}, { connection: { scope: 'shared', state: null } })}
        ctx={c}
      />,
    )
    expect(screen.getByText('Connected')).toBeInTheDocument()
  })

  it('says what a skill does from its own line, else the first sentence', () => {
    expect(whatItDoes(at('skill', { what_it_does: 'Charts any table.' }))).toBe('Charts any table.')
    expect(
      whatItDoes(at('skill', {}, { description: 'Builds charts. Covers three layers.' })),
    ).toBe('Builds charts.')
  })
})

describe('Plugins details panel', () => {
  const handlers = {
    instanceName: 'Acme',
    onShare: vi.fn(),
    onMakePrivate: vi.fn(),
    isAdmin: false,
  }
  const labels = (facts: { label: string }[]) => facts.map((f) => f.label)

  it('shows sharing only on your own items, and who made a shared one', async () => {
    const { catalogFacts } = await import('./LibraryDrawer')
    const theirs = at('skill', { ownership: 'shared_with_me', owner_label: 'Olga Petrova' })
    const mine = at('skill', {
      ownership: 'mine',
      visibility: 'private',
      visibility_label: 'Private',
    })
    const shared = labels(catalogFacts(theirs, handlers))
    expect(shared).toContain('Made by')
    expect(shared).toContain('Your agents')
    expect(shared).not.toContain('Sharing')
    expect(shared).not.toContain('Used by')
    expect(labels(catalogFacts(mine, handlers))).toContain('Sharing')
  })
})
