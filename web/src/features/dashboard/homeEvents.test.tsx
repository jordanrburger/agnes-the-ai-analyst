import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { MetricTile, MetricTileSuggested } from '../../patterns/MetricTile'
import {
  HOME_ITEM_NUMBER,
  homeItemOf,
  inboxKind,
  needsYouTrack,
  trackKind,
  useHomeEvents,
} from './homeEvents'

function fakeApi() {
  const POST = vi.fn(() => Promise.resolve({}))
  return { api: { POST } as unknown as ApiClient, POST }
}

function Harness({
  api,
  paused = false,
  enabled = true,
}: {
  api: ApiClient
  paused?: boolean
  enabled?: boolean
}) {
  useHomeEvents(api, { layout: 'focus', enabled, paused })
  return (
    <div>
      <MetricTile
        track={{ item: HOME_ITEM_NUMBER, kind: 'metric' }}
        label="Revenue"
        state={{ kind: 'ready', value: '1 204 300 Kč' }}
        onOpen={() => undefined}
        onRemove={() => undefined}
      />
      <MetricTile
        label="Suggested"
        state={{ kind: 'ready', value: '12' }}
        onOpen={() => undefined}
      />
      <MetricTileSuggested
        track={{ item: HOME_ITEM_NUMBER, kind: 'agent' }}
        label="Overdue invoices"
        value="12"
        href="/agents/a1/runs/r1"
        onOpen={() => undefined}
      />
      <button type="button" {...needsYouTrack('finding')}>
        Bank balance does not match
      </button>
      <a href="/inbox/review-1" {...needsYouTrack('review')}>
        Quarterly review
      </a>
      <button type="button">Customize</button>
    </div>
  )
}

const opened = (POST: ReturnType<typeof fakeApi>['POST']) =>
  POST.mock.calls
    .map((call) => (call as unknown[])[1] as { body: { event: string } })
    .filter((arg) => arg.body.event === 'home.item_opened')
    .map((arg) => arg.body)

describe('trackKind and inboxKind', () => {
  it('keeps only kinds from the closed list', () => {
    expect(trackKind('metric')).toBe('metric')
    expect(trackKind('Revenue for ana@example.com')).toBe('other')
    expect(trackKind(undefined)).toBeUndefined()
  })

  it('maps an Inbox item kind onto the closed list', () => {
    expect(inboxKind('artifact_code_review')).toBe('review')
    expect(inboxKind('chat_approval')).toBe('approval')
    expect(inboxKind('chat_question')).toBe('question')
    expect(inboxKind('close_finding')).toBe('finding')
    expect(inboxKind('task_assigned')).toBe('task')
    expect(inboxKind('something_new')).toBe('other')
    expect(inboxKind(null)).toBe('other')
  })
})

describe('homeItemOf', () => {
  it('ignores clicks outside a marked item', () => {
    expect(homeItemOf(null)).toBeNull()
    expect(homeItemOf(document.body)).toBeNull()
  })
})

describe('useHomeEvents', () => {
  it('records one view, then numbers and Needs you items opened, never menus or unmarked tiles', () => {
    const { api, POST } = fakeApi()
    const { rerender } = render(<Harness api={api} />)
    expect(POST).toHaveBeenCalledWith('/api/me/home-events', {
      body: { event: 'home.viewed', layout: 'focus' },
    })
    rerender(<Harness api={api} />)
    expect(
      POST.mock.calls.filter((call) => JSON.stringify(call).includes('home.viewed')),
    ).toHaveLength(1)

    const [revenue, suggested] = Array.from(
      document.querySelectorAll<HTMLElement>('.metric-tile__link'),
    ) as [HTMLElement, HTMLElement]
    const revenueTile = revenue.closest('.metric-tile') as HTMLElement
    fireEvent.click(revenue)
    fireEvent.click(screen.getByRole('button', { name: 'Bank balance does not match' }))
    fireEvent.click(screen.getByText('Overdue invoices'))
    fireEvent.click(suggested)
    fireEvent.click(screen.getByRole('button', { name: 'Customize' }))
    for (const control of revenueTile.querySelectorAll<HTMLElement>(
      'button:not(.metric-tile__link)',
    ))
      fireEvent.click(control)

    expect(opened(POST)).toEqual([
      { event: 'home.item_opened', item: 'number', kind: 'metric' },
      { event: 'home.item_opened', item: 'needs_you', kind: 'finding' },
      { event: 'home.item_opened', item: 'number', kind: 'agent' },
    ])
  })

  it('counts a middle-click only on a link, never a right-click or a button', () => {
    const { api, POST } = fakeApi()
    render(<Harness api={api} />)
    const link = screen.getByRole('link', { name: 'Quarterly review' })
    const button = screen.getByRole('button', { name: 'Bank balance does not match' })
    fireEvent(link, new MouseEvent('auxclick', { bubbles: true, button: 1 }))
    fireEvent(link, new MouseEvent('auxclick', { bubbles: true, button: 2 }))
    fireEvent(button, new MouseEvent('auxclick', { bubbles: true, button: 1 }))
    expect(opened(POST)).toEqual([{ event: 'home.item_opened', item: 'needs_you', kind: 'review' }])
  })

  it('records nothing while Home is being arranged', () => {
    const arranging = fakeApi()
    render(<Harness api={arranging.api} paused />)
    fireEvent.click(screen.getByRole('button', { name: 'Bank balance does not match' }))
    expect(opened(arranging.POST)).toEqual([])
  })

  it('sends nothing at all when disabled', () => {
    const off = fakeApi()
    render(<Harness api={off.api} enabled={false} />)
    fireEvent.click(screen.getByRole('button', { name: 'Bank balance does not match' }))
    expect(off.POST).not.toHaveBeenCalled()
  })
})
