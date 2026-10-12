import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RUN, RUN_UPDATE, RUNS_SETTLE, STEP } from './events'
import { TranscriptItemsIsland } from './TranscriptItemsIsland'

let mount: HTMLElement
let slot: HTMLElement

function fire(type: string, detail?: unknown) {
  act(() => {
    document.dispatchEvent(new CustomEvent(type, { detail }))
  })
}

function step(stepId: string, fields: Record<string, unknown>) {
  fire(STEP, { runId: 'r-1', stepId, ...fields })
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  mount = document.createElement('div')
  slot = document.createElement('div')
  document.body.append(mount, slot)
})

afterEach(() => {
  vi.useRealTimers()
  mount.remove()
  slot.remove()
})

describe('the step trail', () => {
  it('names the running step with its elapsed time, then folds to a past-tense summary', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(RUN, { id: 'r-1', slot, live: true })
    step('s-1', {
      tool: 'mcp__agnes__catalog',
      present: 'Reading the data catalog',
      past: 'Read the data catalog',
      state: 'done',
    })
    step('s-2', {
      tool: 'mcp__agnes__query',
      present: 'Querying data',
      past: 'Queried data',
      state: 'running',
      startedAt: Date.now(),
    })
    act(() => {
      vi.advanceTimersByTime(3000)
    })
    expect(slot.textContent).toContain('Querying data · 3s')
    step('s-2', { state: 'error', errorText: 'Table with name order_lines does not exist!' })
    step('s-3', {
      tool: 'mcp__agnes__query',
      present: 'Querying orders',
      past: 'Queried orders',
      state: 'done',
    })
    fire(RUN_UPDATE, { id: 'r-1', recovered: true })
    fire(RUNS_SETTLE)
    expect(slot.textContent).toContain('3 steps · 1 retried')
    expect(slot.textContent).not.toContain('failed')
    expect(slot.textContent).toContain('Table with name order_lines does not exist!')
  })

  it('only calls a failure retried when the same tool later worked', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(RUN, { id: 'r-1', slot, live: false })
    step('s-1', { tool: 'q', present: 'Querying data', past: 'Queried data', state: 'error' })
    step('s-2', {
      tool: 'c',
      present: 'Reading the catalog',
      past: 'Read the catalog',
      state: 'done',
    })
    fire(RUN_UPDATE, { id: 'r-1', recovered: true })
    expect(slot.textContent).toContain('2 steps · 1 failed')
    expect(slot.textContent).not.toContain('retried')
  })

  it('says how many steps failed when nothing recovered', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(RUN, { id: 'r-1', slot, live: false })
    step('s-1', { tool: 'q', present: 'Querying data', past: 'Queried data', state: 'error' })
    step('s-2', { tool: 'q', present: 'Querying data', past: 'Queried data', state: 'done' })
    expect(slot.textContent).toContain('2 steps · 1 failed')
  })

  it('marks a step the turn stopped under as not finished', () => {
    render(<TranscriptItemsIsland mount={mount} />)
    fire(RUN, { id: 'r-1', slot, live: true })
    step('s-1', {
      tool: 'Bash',
      present: 'Running a command',
      past: 'Ran a command',
      state: 'running',
      startedAt: Date.now(),
    })
    step('s-2', { tool: 'q', present: 'Querying data', past: 'Queried data', state: 'done' })
    fire(RUNS_SETTLE)
    expect(slot.textContent).toContain('did not finish')
    expect(slot.textContent).toContain('2 steps · 1 stopped')
    expect(slot.querySelector('[data-variant="success"]')).toBeNull()
  })

  it('shows the result first and the input after it behind Details', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    render(<TranscriptItemsIsland mount={mount} />)
    fire(RUN, { id: 'r-1', slot, live: false })
    const result = Object.assign(document.createElement('div'), { textContent: '3 rows' })
    const input = Object.assign(document.createElement('div'), { textContent: 'SELECT 1' })
    step('s-1', {
      tool: 'q',
      present: 'Querying data',
      past: 'Queried data',
      state: 'done',
      resultNode: result,
      inputNodes: [input],
    })
    await user.click(screen.getByRole('button', { name: /Queried data/ }))
    await user.click(screen.getByRole('button', { name: 'Details' }))
    const detail = slot.querySelector('.transcript-step__detail')
    expect(detail?.textContent).toBe('3 rowsSELECT 1')
  })
})
