import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../../api/client'
import { watchTarget } from './OtherSections'
import { SHEET_TARGETS, focusSheetTarget, sectionFor } from './SettingsSheet'
import { dataSummary, type ArtifactWithSettings, type SettingsContext } from './model'
import { CommentRulesSection, LifecycleSection, ReachSection } from './sections'

const api = createApiClient('', 'http://localhost')

function wrap(node: ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <div id="sheet-pd-settings">{node}</div>
    </QueryClientProvider>,
  )
}

const ctx = {
  reach: {
    who: { text: 'Shared with 2 groups' },
    data: { text: 'No live data' },
    checks: [],
  },
  remind_agent_ref: null,
} as unknown as SettingsContext

const artifact = (over: Partial<ArtifactWithSettings> = {}) =>
  ({ id: 'p1', status: 'final', expires_at: '2026-12-01', ...over }) as ArtifactWithSettings

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn()
})

afterEach(() => vi.restoreAllMocks())

describe('sheet landings', () => {
  it('opens Lifecycle for the status and valid-until links, and the first section for the sheet', () => {
    expect(SHEET_TARGETS).toEqual(
      expect.arrayContaining([
        'pd-sheet',
        'lifecycle',
        'pd-status',
        'pd-valid-until',
        'pd-access',
        'pd-comments',
      ]),
    )
    expect(sectionFor('lifecycle')).toBe('general')
    expect(sectionFor('pd-status')).toBe('general')
    expect(sectionFor('pd-valid-until')).toBe('general')
    expect(sectionFor('pd-access')).toBe('access')
    expect(sectionFor('pd-comments')).toBe('access')
    expect(sectionFor('pd-analytics')).toBe('access')
    expect(sectionFor('pd-sheet')).toBe('general')
    expect(sectionFor('pd-transfer')).toBe('ownership')
  })

  it('opens the one Space and pages section for both links', () => {
    expect(SHEET_TARGETS).toEqual(expect.arrayContaining(['pd-space', 'pd-pages']))
    expect(sectionFor('pd-space')).toBe('space')
    expect(sectionFor('pd-pages')).toBe('space')
  })

  it('focuses Valid until for #lifecycle and its alias, and Status for #pd-status', () => {
    wrap(<LifecycleSection api={api} id="p1" a={artifact()} ctx={ctx} owner />)
    expect(focusSheetTarget('lifecycle')).toBe(screen.getByLabelText('Valid until'))
    expect(document.activeElement).toBe(screen.getByLabelText('Valid until'))
    expect(focusSheetTarget('pd-valid-until')).toBe(screen.getByLabelText('Valid until'))
    const status = focusSheetTarget('pd-status')
    expect(status?.id).toBe(screen.getByText('Status').closest('label')?.htmlFor)
  })

  it('falls back to Status when Valid until is off for a draft', () => {
    wrap(<LifecycleSection api={api} id="p1" a={artifact({ status: 'draft' })} ctx={ctx} owner />)
    const focused = focusSheetTarget('lifecycle')
    expect(focused).not.toBe(screen.getByLabelText('Valid until'))
    expect(focused?.id).toBe(screen.getByText('Status').closest('label')?.htmlFor)
  })
})

describe('sharing for people who are not the owner', () => {
  const groups = [
    { id: 'g1', name: 'Finance', level: 'contribute', is_everyone: false, members: 4 },
    { id: 'g2', name: 'Everyone', level: 'read', is_everyone: true, members: null },
  ]
  const reach = (owner: boolean) => (
    <ReachSection
      ctx={ctx}
      owner={owner}
      manage={owner}
      trashed={false}
      isAdmin={false}
      groups={groups}
      onShare={vi.fn()}
      onData={vi.fn()}
    />
  )

  it('lists groups with role and member count, and the role legend', () => {
    wrap(reach(false))
    expect(screen.getByText('Finance')).toBeTruthy()
    expect(screen.getByText('4 members')).toBeTruthy()
    expect(screen.getByText('Commenter')).toBeTruthy()
    expect(screen.getAllByText('Everyone').length).toBeGreaterThan(1)
    expect(screen.getByText(/Editor publishes new versions and changes settings/)).toBeTruthy()
  })

  it('leaves the list to the Share dialog for the owner', () => {
    wrap(reach(true))
    expect(screen.queryByText('Groups with access')).toBeNull()
  })

  it('gives an Editor who is not the owner a way to the guests, and no Share', async () => {
    const onGuests = vi.fn()
    wrap(
      <ReachSection
        ctx={ctx}
        owner={false}
        manage
        trashed={false}
        isAdmin={false}
        groups={groups}
        onShare={vi.fn()}
        onData={vi.fn()}
        onGuests={onGuests}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Share…' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Manage guests…' }))
    expect(onGuests).toHaveBeenCalledTimes(1)
  })
})

describe('comment rules a reader sees', () => {
  it('includes whether readers can send answers', () => {
    wrap(
      <CommentRulesSection
        api={api}
        id="p1"
        a={artifact({ form_responses: true })}
        editable={false}
      />,
    )
    expect(screen.getByText('Readers can send answers from the page')).toBeTruthy()
    expect(screen.getByText('Yes')).toBeTruthy()
  })
})

describe('dataSummary', () => {
  const base = { mode: 'shared', can_refresh: false, queries: [] }
  it('says when the next refresh is possible and that the last one failed', () => {
    const text = dataSummary(
      {
        ...base,
        next_allowed_at: '2026-10-30T14:00:00Z',
        queries: [{ name: 'q', refreshed_at: null, last_error: 'boom' }],
      } as never,
      'shared',
    )
    expect(text).toMatch(/^Not refreshed yet\./)
    expect(text).toMatch(/Next refresh possible at \S/)
    expect(text).toMatch(/The last refresh of a query failed$/)
  })

  it('keeps the off and per-reader sentences', () => {
    expect(dataSummary(base as never, 'none')).toBe('Live data is off for this artifact.')
    expect(dataSummary(base as never, 'viewer')).toMatch(/when they open the artifact/)
  })
})

describe('watchTarget', () => {
  it('names the agent, where it writes and how often', () => {
    expect(
      watchTarget({
        id: 'w1',
        target_kind: 'agent',
        agent_slug: 'artifact-watcher',
        deliver_to: 'agnes',
        digest_minutes: 15,
      }),
    ).toMatch(/^Artifact watcher → .+, .+/)
    expect(watchTarget({ id: 'w2', target_kind: 'url' })).toBeNull()
  })
})
