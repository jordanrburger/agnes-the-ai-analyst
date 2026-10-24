import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { ANSWER, OPEN, RESOLVED } from './events'
import { QuestionPanelIsland } from './QuestionPanelIsland'

let mount: HTMLElement
let slot: HTMLElement
let sent: unknown[]
const onAnswer = (e: Event) => sent.push((e as CustomEvent).detail)

function fire(type: string, detail?: unknown) {
  act(() => {
    document.dispatchEvent(new CustomEvent(type, { detail }))
  })
}

function openApproval(extra: Record<string, unknown> = {}) {
  fire(OPEN, {
    kind: 'approval',
    requestId: 'a-1',
    brand: 'Agnes',
    question: 'Permanently delete Q3 board deck?',
    consequences: ["This can't be undone."],
    object: { type: 'facts', facts: [{ label: 'Artifact', value: 'Q3 board deck' }] },
    allowLabel: 'Delete forever',
    denyLabel: 'Keep it',
    danger: true,
    recordSlot: slot,
    ...extra,
  })
}

beforeEach(() => {
  mount = document.createElement('div')
  slot = document.createElement('div')
  document.body.append(mount, slot)
  sent = []
  document.addEventListener(ANSWER, onAnswer)
})

afterEach(() => {
  document.removeEventListener(ANSWER, onAnswer)
  mount.remove()
  slot.remove()
})

describe('approvals in the decision panel', () => {
  it('asks the request as a question about the object, with outcome-named buttons', () => {
    render(<QuestionPanelIsland mount={mount} />)
    openApproval()
    expect(screen.getByText('Permanently delete Q3 board deck?')).toBeTruthy()
    expect(screen.getByText("This can't be undone.")).toBeTruthy()
    expect(screen.getByText('Q3 board deck')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Delete forever' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Keep it' })).toBeTruthy()
    expect(mount.dataset.open).toBe('1')
  })

  it('sends the decision and folds to a one-line receipt once resolved', async () => {
    const user = userEvent.setup()
    render(<QuestionPanelIsland mount={mount} />)
    openApproval()
    await user.click(screen.getByRole('button', { name: 'Keep it' }))
    expect(sent).toEqual([{ requestId: 'a-1', kind: 'approval', decision: 'deny' }])
    fire(RESOLVED, { requestId: 'a-1', decision: 'deny' })
    expect(screen.queryByRole('button', { name: 'Delete forever' })).toBeNull()
    expect(slot.querySelector('.status-mark__label')?.textContent).toBe('You declined')
    expect(slot.textContent).toContain('Permanently delete Q3 board deck')
    expect(mount.dataset.open).toBeUndefined()
  })

  it('renders a proposed page in a frame with scripts and network off', () => {
    render(<QuestionPanelIsland mount={mount} />)
    openApproval({ object: { type: 'page', html: '<h1>Deck</h1><script>alert(1)</script>' } })
    const frame = document.querySelector('iframe')
    expect(frame?.getAttribute('sandbox')).toBe('')
    expect(frame?.getAttribute('srcdoc')).toContain("default-src 'none'")
  })

  it('announces the request to screen readers while it waits', () => {
    render(<QuestionPanelIsland mount={mount} />)
    openApproval()
    expect(screen.getByRole('status').textContent).toBe(
      'Agnes needs your OK: Permanently delete Q3 board deck?',
    )
  })
})
