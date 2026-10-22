import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@keboola/design'
import { CatalogAction, catalogGroups, catalogOrder, Provenance, whatItDoes } from './catalog'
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
  })

  it('marks verified items with an icon and never prints the owner next to the name', () => {
    const org = at('skill', { trust_level: 'org', owner_label: 'You', ownership: 'mine' })
    const { rerender } = render(
      <TooltipProvider>
        <Provenance entry={org} iconOnly />
      </TooltipProvider>,
    )
    expect(screen.getByRole('img', { name: 'Verified' })).toBeInTheDocument()
    expect(screen.queryByText('Verified')).not.toBeInTheDocument()
    rerender(
      <TooltipProvider>
        <Provenance entry={at('skill', { owner_label: 'You', ownership: 'mine' })} iconOnly />
      </TooltipProvider>,
    )
    expect(screen.queryByText('You')).not.toBeInTheDocument()
  })

  it('puts connections that need your sign-in first', () => {
    const waiting = at(
      'mcp_source',
      {},
      { connection: { scope: 'per_user', state: 'sign_in_needed' } },
    )
    const shared = at('mcp_source', {}, { connection: { scope: 'shared', state: null } })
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

  it('opens the sign-in panel from Sign in or Reconnect, and shows Ready for a shared one', async () => {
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
    expect(screen.getByText('Ready')).toBeInTheDocument()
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

  it('says who made it and which of your agents use it, never "no agent" next to Added', async () => {
    const { catalogFacts } = await import('./LibraryDrawer')
    const theirs = at('skill', { ownership: 'shared_with_me', owner_label: 'Olga Petrova' })
    const facts = catalogFacts(theirs, handlers)
    expect(labels(facts)).toContain('Made by')
    expect(labels(facts)).toContain('Your agents')
    expect(labels(facts)).not.toContain('Sharing')
    expect(labels(facts)).not.toContain('Used by')
  })

  it('shows sharing only on your own items', async () => {
    const { catalogFacts } = await import('./LibraryDrawer')
    const mine = at('skill', {
      ownership: 'mine',
      visibility: 'private',
      visibility_label: 'Private',
    })
    expect(labels(catalogFacts(mine, handlers))).toContain('Sharing')
  })
})
