import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { syncRailBadge } from './railBadge'

const STATIC_JS = join(__dirname, '..', '..', '..', '..', 'app', 'web', 'static', 'js')
const RUN_STATUS = readFileSync(join(STATIC_JS, 'components', 'run_status.js'), 'utf8')
const RAIL_MENU = readFileSync(join(STATIC_JS, 'rail_menu.js'), 'utf8')

type RunStatus = { setAttentionCount: (n: number) => void }

function rail() {
  document.body.innerHTML =
    '<button id="rail-collapse-toggle" class="has-unread"></button>' +
    '<a id="nav-notifications"><span class="rail-i-attn" data-rail-badge="notifications">5</span></a>' +
    '<a id="nav-agents"><span class="rail-i-attn">3</span></a>'
  new Function(RUN_STATUS)()
  new Function(RAIL_MENU)()
  return (window as unknown as { runStatus: RunStatus }).runStatus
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
  delete document.documentElement.dataset.look
  document.documentElement.removeAttribute('data-agents-inbox-next')
})

describe('rail badges', () => {
  it('the agents setter never touches the notifications badge', () => {
    const runStatus = rail()
    runStatus.setAttentionCount(7)
    expect(badge('nav-agents')?.textContent).toBe('7')
    expect(badge('nav-notifications')?.textContent).toBe('5')
    runStatus.setAttentionCount(0)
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

  it('the new look with the Agents and Inbox switch adds the agents and admin checks waiting', () => {
    rail()
    syncRailBadge({ ...counts(5, 0, 0), agents_need_you: 2, admin_signals: 3 })
    expect(badge('nav-notifications')?.textContent).toBe('5')
    document.documentElement.dataset.look = 'next'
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

  it('the phone menu button shows a dot only while something is new', () => {
    rail()
    syncRailBadge(counts(4, 0, 0))
    expect(menu()?.classList.contains('has-unread')).toBe(false)
    expect(menu()?.getAttribute('aria-label')).toBe('Menu')
    syncRailBadge(counts(4, 1, 0))
    expect(menu()?.classList.contains('has-unread')).toBe(true)
    expect(menu()?.getAttribute('aria-label')).toBe('Menu — new notifications')
  })
})
