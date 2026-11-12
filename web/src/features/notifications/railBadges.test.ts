import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { syncAgentsBadge } from '../agents-list/pendingAcks'
import { syncRailBadge, useRailBell } from './railBadge'

function rail() {
  document.body.innerHTML =
    '<a id="nav-notifications"><span class="rail-i-attn" data-rail-badge="notifications">5</span></a>' +
    '<a id="nav-agents"><span class="rail-i-attn">3</span></a>'
}

const counts = (needs_you: number, needs_you_new: number, updates_unread: number) => ({
  needs_you,
  needs_you_new,
  updates_unread,
})
const badge = (id: string) => document.querySelector(`#${id} .rail-i-attn`)

afterEach(() => {
  document.body.innerHTML = ''
  document.documentElement.removeAttribute('data-agents-inbox-next')
})

describe('rail badges', () => {
  it('the agents setter never touches the notifications badge', () => {
    rail()
    syncAgentsBadge(7)
    expect(badge('nav-agents')?.textContent).toBe('7')
    expect(badge('nav-notifications')?.textContent).toBe('5')
    syncAgentsBadge(0)
    expect(badge('nav-agents')).toBeNull()
    expect(badge('nav-notifications')?.textContent).toBe('5')
  })

  it('the React rail follows every sync without a reload', () => {
    const first = { needs_you: 4, needs_you_new: true, updates_unread: false, label: 'Inbox' }
    const { result } = renderHook(() => useRailBell(first))
    act(() => syncRailBadge({ ...counts(3, 0, 1), agents_need_you: 2 }))
    expect(result.current).toEqual({
      needs_you: 3,
      needs_you_new: false,
      updates_unread: true,
      label: 'Inbox — 3 need you, 1 unread update',
    })
    document.documentElement.setAttribute('data-agents-inbox-next', '')
    act(() => syncRailBadge({ ...counts(3, 1, 0), agents_need_you: 2, admin_signals: 1 }))
    expect(result.current).toEqual({
      needs_you: 6,
      needs_you_new: true,
      updates_unread: false,
      label: 'Inbox — 6 need you, 1 new',
    })
  })
})
