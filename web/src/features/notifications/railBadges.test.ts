import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { syncRailBadge } from './railBadge'

const RUN_STATUS = readFileSync(
  join(
    __dirname,
    '..',
    '..',
    '..',
    '..',
    'app',
    'web',
    'static',
    'js',
    'components',
    'run_status.js',
  ),
  'utf8',
)

type RunStatus = { setAttentionCount: (n: number) => void }

function rail() {
  document.body.innerHTML =
    '<a id="nav-notifications"><span class="rail-i-attn" data-rail-badge="notifications">5</span></a>' +
    '<a id="nav-agents"><span class="rail-i-attn">3</span></a>'
  new Function(RUN_STATUS)()
  return (window as unknown as { runStatus: RunStatus }).runStatus
}

const badge = (id: string) => document.querySelector(`#${id} .rail-i-attn`)

afterEach(() => {
  document.body.innerHTML = ''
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
    syncRailBadge(12)
    expect(badge('nav-notifications')?.textContent).toBe('9+')
    expect(badge('nav-agents')?.textContent).toBe('3')
    syncRailBadge(0)
    expect(badge('nav-notifications')).toBeNull()
    expect(badge('nav-agents')?.textContent).toBe('3')
  })

  it('the phone menu button shows a dot only while something is unread', () => {
    rail()
    document.body.insertAdjacentHTML(
      'beforeend',
      '<button id="rail-collapse-toggle" class="has-unread"></button>',
    )
    const toggle = document.getElementById('rail-collapse-toggle')
    syncRailBadge(0)
    expect(toggle?.classList.contains('has-unread')).toBe(false)
    expect(toggle?.getAttribute('aria-label')).toBe('Menu')
    syncRailBadge(2)
    expect(toggle?.classList.contains('has-unread')).toBe(true)
    expect(toggle?.getAttribute('aria-label')).toBe('Menu — unread notifications')
  })
})
