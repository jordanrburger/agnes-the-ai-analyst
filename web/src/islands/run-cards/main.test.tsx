import { afterEach, describe, expect, it } from 'vitest'
import type { RunCardData, RunCardHandlers } from '../../features/agent-conversation/runCardModel'
import { runCards } from './main'

const card: RunCardData = {
  type: 'stopped',
  items: [{ run_id: 'r1', schedule_name: 'Weekly close', moment: '2026-10-15T09:00:00Z' }],
  expanded: false,
  working: false,
  live: true,
  now: new Date('2026-10-15T12:00:00Z').getTime(),
}

const on: RunCardHandlers = {
  onAsk: () => undefined,
  onDetails: () => undefined,
  onRunAgain: () => undefined,
  onStop: () => undefined,
  onToggle: () => undefined,
}

afterEach(() => {
  document.body.replaceChildren()
})

describe('run cards island', () => {
  it('registers the window API and renders into a placeholder', () => {
    expect(window.agnesRunCards).toBe(runCards)
    const el = document.createElement('div')
    document.body.append(el)
    runCards.render(el, card, on)
    expect(el.textContent).toContain('Stopped · Weekly close')
  })
})
