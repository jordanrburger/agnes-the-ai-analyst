import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { syncAgentsBadge } from '../agents-list/pendingAcks'
import { syncRailBadge, useRailBell } from './railBadge'

const STATIC_JS = join(__dirname, '..', '..', '..', '..', 'app', 'web', 'static', 'js')
const RAIL_MENU = readFileSync(join(STATIC_JS, 'rail_menu.js'), 'utf8')

function rail() {
  document.body.innerHTML =
    '<button id="rail-collapse-toggle" class="has-unread"></button>' +
    '<a id="nav-notifications"><span class="rail-i-attn" data-rail-badge="notifications">5</span></a>' +
    '<a id="nav-agents"><span class="rail-i-attn">3</span></a>'
  new Function(RAIL_MENU)()
}

const counts = (needs_you: number, needs_you_new: number, updates_unread: number) => ({
  needs_you,
  needs_you_new,
  updates_unread,
})
const badge = (id: string) => document.querySelector(`#${id} .rail-i-attn`)
const dot = () => document.querySelector('#nav-notifications [data-rail-dot="notifications"]')
const bell = () => document.getElementById('nav-notifications')
const menu = () => document.getElementById('rail-collapse-toggle')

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

  it('the notifications setter never touches the agents badge', () => {
    rail()
    syncRailBadge(counts(12, 1, 0))
    expect(badge('nav-notifications')?.textContent).toBe('12')
    expect(badge('nav-agents')?.textContent).toBe('3')
    syncRailBadge(counts(0, 0, 0))
    expect(badge('nav-notifications')).toBeNull()
    expect(badge('nav-agents')?.textContent).toBe('3')
  })

  it('the number counts what needs you and is highlighted only while some of it is new', () => {
    rail()
    syncRailBadge(counts(6, 2, 0))
    expect(badge('nav-notifications')?.className).toBe('rail-i-attn')
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox — 6 need you, 2 new')
    syncRailBadge(counts(6, 0, 0))
    expect(badge('nav-notifications')?.className).toBe('rail-i-attn is-quiet')
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox — 6 need you')
  })

  it('the number stops at 99+ and the label says the same', () => {
    rail()
    syncRailBadge(counts(99, 99, 0))
    expect(badge('nav-notifications')?.textContent).toBe('99')
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox — 99 need you, 99 new')
    syncRailBadge(counts(100, 140, 0))
    expect(badge('nav-notifications')?.textContent).toBe('99+')
    expect(badge('nav-notifications')?.className).toBe('rail-i-attn is-wide')
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox — 99+ need you, 99+ new')
    syncRailBadge(counts(99, 1, 0))
    expect(badge('nav-notifications')?.className).toBe('rail-i-attn')
  })

  it('the Agents and Inbox switch adds the agents and admin checks waiting, with or without the new look', () => {
    rail()
    syncRailBadge({ ...counts(5, 0, 0), agents_need_you: 2, admin_signals: 3 })
    expect(badge('nav-notifications')?.textContent).toBe('5')
    document.documentElement.setAttribute('data-agents-inbox-next', '')
    syncRailBadge({ ...counts(5, 0, 0), agents_need_you: 2, admin_signals: 3 })
    expect(badge('nav-notifications')?.textContent).toBe('10')
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox — 10 need you')
  })

  it('unread updates show a dot, not a number', () => {
    rail()
    syncRailBadge(counts(0, 0, 3))
    expect(badge('nav-notifications')).toBeNull()
    expect(dot()).not.toBeNull()
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox — 3 unread updates')
    syncRailBadge(counts(0, 0, 0))
    expect(dot()).toBeNull()
    expect(bell()?.getAttribute('aria-label')).toBe('Inbox')
  })

  it('the menu button shows a dot only while something is new', () => {
    rail()
    syncRailBadge(counts(4, 0, 0))
    expect(menu()?.classList.contains('has-unread')).toBe(false)
    expect(menu()?.getAttribute('aria-label')).toBe('Menu')
    syncRailBadge(counts(4, 1, 0))
    expect(menu()?.classList.contains('has-unread')).toBe(true)
    expect(menu()?.getAttribute('aria-label')).toBe('Menu — new notifications')
  })

  it('the React rail follows every sync without a reload', () => {
    rail()
    const first = { needs_you: 4, needs_you_new: true, updates_unread: false, label: 'Inbox' }
    const { result } = renderHook(() => useRailBell(first))
    act(() => syncRailBadge({ ...counts(3, 0, 1), agents_need_you: 2 }))
    expect(result.current).toMatchObject({
      needs_you: 3,
      needs_you_new: false,
      updates_unread: true,
    })
    expect(result.current.label).toBe(bell()?.getAttribute('aria-label'))
    document.documentElement.setAttribute('data-agents-inbox-next', '')
    act(() => syncRailBadge({ ...counts(3, 1, 0), agents_need_you: 2, admin_signals: 1 }))
    expect(result.current).toMatchObject({
      needs_you: 6,
      needs_you_new: true,
      updates_unread: false,
    })
    expect(result.current.label).toBe(bell()?.getAttribute('aria-label'))
  })
})
