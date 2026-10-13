import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  ANSWER,
  CLEAR,
  OPEN,
  RECORDS_CLEAR,
  REOPEN,
  RESOLVED,
  asOpen,
  type QuestionSpec,
} from './events'
import { OTHER, answerFor } from './QuestionPanel'
import { QuestionPanelIsland } from './QuestionPanelIsland'

const DECISION: QuestionSpec = {
  header: 'Decision',
  question: 'What decision should this report support?',
  multiSelect: false,
  options: [
    { label: 'Renewal focus (Recommended)', description: 'Judged on MRR movement.' },
    { label: 'Cloud cost target', description: 'Judged on infra cost.' },
  ],
}

const SECTIONS: QuestionSpec = {
  header: 'Sections',
  question: 'Which sections should it include?',
  multiSelect: true,
  options: [{ label: 'KPI summary' }, { label: 'Risks' }],
}

let mount: HTMLElement
let slot: HTMLElement
let sent: unknown[]
const onAnswer = (e: Event) => sent.push((e as CustomEvent).detail)

function fire(type: string, detail?: unknown) {
  act(() => {
    document.dispatchEvent(new CustomEvent(type, { detail }))
  })
}

function open(requestId = 'q-1', questions: QuestionSpec[] = [DECISION, SECTIONS]) {
  fire(OPEN, { requestId, brand: 'Agnes', questions, recordSlot: slot })
}

function setup() {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
  render(<QuestionPanelIsland mount={mount} />)
  return user
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  mount = document.createElement('div')
  slot = document.createElement('div')
  document.body.append(mount, slot)
  sent = []
  document.addEventListener(ANSWER, onAnswer)
})

afterEach(() => {
  vi.useRealTimers()
  document.removeEventListener(ANSWER, onAnswer)
  mount.remove()
  slot.remove()
})

describe('QuestionPanelIsland', () => {
  it('reports ready only while mounted', () => {
    const { unmount } = render(<QuestionPanelIsland mount={mount} />)
    expect(mount.dataset.ready).toBe('1')
    unmount()
    expect(mount.dataset.ready).toBeUndefined()
  })

  it('moves on after a pick-one answer and keeps it when going back', async () => {
    const user = setup()
    open()
    expect(screen.getByText('Agnes has 2 questions')).toBeTruthy()
    expect(screen.getByText('1 of 2')).toBeTruthy()
    await user.click(screen.getByRole('radio', { name: /Cloud cost target/ }))
    await act(() => vi.advanceTimersByTimeAsync(300))
    expect(screen.getByText('2 of 2')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Back' }))
    expect(screen.getByRole('radio', { name: /Cloud cost target/ }).dataset.state).toBe('checked')
  })

  it('shows the recommended option as a badge and sends its label unchanged', async () => {
    const user = setup()
    open('q-2', [DECISION])
    expect(screen.getByText('Recommended')).toBeTruthy()
    expect(screen.queryByText(/\(Recommended\)/)).toBeNull()
    await user.click(screen.getByRole('radio', { name: /Renewal focus/ }))
    await user.click(screen.getByRole('button', { name: 'Submit' }))
    expect(sent).toEqual([
      {
        requestId: 'q-2',
        answers: { 'What decision should this report support?': 'Renewal focus (Recommended)' },
      },
    ])
  })

  it('holds Submit until every question is answered', async () => {
    const user = setup()
    open()
    await user.click(screen.getByRole('radio', { name: /Renewal focus/ }))
    await act(() => vi.advanceTimersByTimeAsync(300))
    const submit = screen.getByRole('button', { name: 'Submit' })
    expect((submit as HTMLButtonElement).disabled).toBe(true)
    await user.click(screen.getByRole('checkbox', { name: /KPI summary/ }))
    await user.click(screen.getByRole('checkbox', { name: /Risks/ }))
    await user.click(screen.getByRole('button', { name: 'Submit' }))
    expect(sent).toEqual([
      {
        requestId: 'q-1',
        answers: {
          'What decision should this report support?': 'Renewal focus (Recommended)',
          'Which sections should it include?': 'KPI summary, Risks',
        },
      },
    ])
    expect(mount.dataset.open).toBeUndefined()
  })

  it('takes a typed answer and submits it with Enter', async () => {
    const user = setup()
    open('q-3', [DECISION])
    await user.click(screen.getByRole('textbox', { name: 'Other answer' }))
    expect(sent).toEqual([])
    await user.type(screen.getByRole('textbox', { name: 'Other answer' }), 'Pricing change{Enter}')
    expect(sent).toEqual([
      {
        requestId: 'q-3',
        answers: { 'What decision should this report support?': 'Pricing change' },
      },
    ])
  })

  it('sends a dismissal on Skip and comes back when the host reopens it', async () => {
    const user = setup()
    open()
    await user.click(screen.getByRole('button', { name: 'Skip' }))
    expect(sent).toEqual([{ requestId: 'q-1', dismissed: true }])
    expect(mount.dataset.open).toBeUndefined()
    fire(REOPEN, { requestId: 'q-1' })
    expect(mount.dataset.open).toBe('1')
  })

  it('leaves question and answer in the transcript slot once answered', () => {
    setup()
    open()
    fire(RESOLVED, {
      requestId: 'q-1',
      decision: 'answered',
      answers: { 'What decision should this report support?': 'Renewal focus (Recommended)' },
    })
    expect(screen.queryByRole('region', { name: 'Agnes has 2 questions' })).toBeNull()
    const record = within(slot)
    expect(record.getByText('Agnes asked 2 questions')).toBeTruthy()
    expect(record.getByText('Renewal focus')).toBeTruthy()
    expect(record.getByText('Which sections should it include?')).toBeTruthy()
  })

  it('names a skipped and an interrupted question plainly', () => {
    setup()
    open('q-4', [DECISION])
    fire(RESOLVED, { requestId: 'q-4', decision: 'dismissed' })
    expect(within(slot).getByText('Skipped')).toBeTruthy()
    open('q-5', [DECISION])
    fire(RESOLVED, { requestId: 'q-5', decision: 'cancelled' })
    expect(within(slot).getByText('Not answered')).toBeTruthy()
  })

  it('keeps one panel per request when the host replays it', () => {
    setup()
    open()
    open()
    expect(screen.getAllByRole('region', { name: 'Agnes has 2 questions' })).toHaveLength(1)
  })

  it('drops everything when the conversation is replaced', () => {
    setup()
    const before = screen.queryAllByRole('region')
    open()
    const added = () => screen.queryAllByRole('region').filter((r) => !before.includes(r))
    expect(added().length).toBeGreaterThan(0)
    fire(CLEAR)
    expect(added()).toHaveLength(0)
    expect(mount.dataset.open).toBeUndefined()
  })
})

describe('answers and events', () => {
  it('joins picked labels and a typed answer, ignoring Other when it is not picked', () => {
    expect(answerFor(SECTIONS, ['1', OTHER], ' Appendix ')).toBe('Risks, Appendix')
    expect(answerFor(SECTIONS, ['0'], 'ignored')).toBe('KPI summary')
  })

  it('rejects an open without questions or a record slot', () => {
    expect(asOpen({ requestId: 'x', questions: [], recordSlot: slot })).toBeNull()
    expect(asOpen({ requestId: 'x', questions: [DECISION] })).toBeNull()
  })

  it('takes the same option position on two questions in a row', async () => {
    const user = setup()
    open('q-same', [
      { question: 'First?', multiSelect: false, options: [{ label: 'a1' }, { label: 'a2' }] },
      { question: 'Second?', multiSelect: false, options: [{ label: 'b1' }, { label: 'b2' }] },
    ])
    await user.click(screen.getAllByRole('radio')[0]!)
    await act(async () => {
      vi.advanceTimersByTime(300)
    })
    expect(screen.getByText('Second?')).toBeTruthy()
    await user.click(screen.getAllByRole('radio')[0]!)
    expect((screen.getByRole('button', { name: 'Submit' }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })

  it('hides and shows the questions without losing the pick', async () => {
    const user = setup()
    open('q-1', [SECTIONS])
    await user.click(screen.getAllByRole('checkbox')[1]!)
    await user.click(screen.getByRole('button', { name: 'Hide questions' }))
    expect(screen.queryByRole('checkbox')).toBeNull()
    const show = screen.getByRole('button', { name: 'Show questions' })
    expect(show.getAttribute('aria-expanded')).toBe('false')
    await user.click(show)
    expect(screen.getAllByRole('checkbox')[1]!.getAttribute('aria-checked')).toBe('true')
  })

  it('keeps focus on the toggle when the header hides the questions', async () => {
    const user = setup()
    open('q-1', [SECTIONS])
    screen.getAllByRole('checkbox')[0]!.focus()
    await user.click(screen.getByText('Agnes has a question'))
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Show questions' }))
  })

  it('stays on the question the reader went back to', async () => {
    const user = setup()
    open('q-back', [
      { question: 'First?', multiSelect: false, options: [{ label: 'a1' }, { label: 'a2' }] },
      { question: 'Second?', multiSelect: false, options: [{ label: 'b1' }, { label: 'b2' }] },
    ])
    await user.click(screen.getAllByRole('radio')[0]!)
    await user.click(screen.getByRole('button', { name: 'Next' }))
    await user.click(screen.getByRole('button', { name: 'Back' }))
    await act(async () => {
      vi.advanceTimersByTime(400)
    })
    expect(screen.getByText('First?')).toBeTruthy()
  })

  it('drops answered records when the transcript is redrawn', () => {
    setup()
    open('q-r', [DECISION])
    fire(RESOLVED, {
      requestId: 'q-r',
      decision: 'answered',
      answers: { [DECISION.question]: 'Cloud cost target' },
    })
    expect(slot.textContent).not.toBe('')
    fire(RECORDS_CLEAR)
    expect(slot.textContent).toBe('')
  })

  describe('composer placeholder', () => {
    let input: HTMLTextAreaElement

    beforeEach(() => {
      input = document.createElement('textarea')
      input.id = 'chat-input'
      input.placeholder = 'Ask a question…'
      document.body.append(input)
    })

    afterEach(() => input.remove())

    it('points at the open question and gives its own wording back', async () => {
      const user = setup()
      open()
      expect(input.placeholder).toBe('Pick an answer above…')
      await user.click(screen.getByRole('button', { name: 'Skip' }))
      expect(input.placeholder).toBe('Ask a question…')
      fire(REOPEN, { requestId: 'q-1' })
      expect(input.placeholder).toBe('Pick an answer above…')
    })

    it('switches wording when an approval follows a question', () => {
      setup()
      open()
      fire(OPEN, {
        kind: 'approval',
        requestId: 'a-1',
        brand: 'Agnes',
        question: 'Publish it?',
        consequences: [],
        object: { type: 'facts', facts: [] },
        allowLabel: 'Publish',
        denyLabel: "Don't publish",
        recordSlot: slot,
      })
      expect(input.placeholder).toBe('Pick an answer above…')
      fire(RESOLVED, { requestId: 'q-1', decision: 'answered', answers: {} })
      expect(input.placeholder).toBe('Pick an option above…')
      fire(RESOLVED, { requestId: 'a-1', decision: 'allow' })
      expect(input.placeholder).toBe('Ask a question…')
    })

    it('keeps wording written for the chat while the question was open', () => {
      setup()
      open()
      input.dataset.decisionPlaceholderSaved = 'Reply to Weekly digest…'
      fire(CLEAR)
      expect(input.placeholder).toBe('Reply to Weekly digest…')
      open('q-2')
      input.placeholder = 'This agent is paused'
      fire(CLEAR)
      expect(input.placeholder).toBe('This agent is paused')
    })

    it('gives the wording back on unmount', () => {
      const { unmount } = render(<QuestionPanelIsland mount={mount} />)
      open()
      unmount()
      expect(input.placeholder).toBe('Ask a question…')
      expect(input.dataset.decisionPlaceholderSaved).toBeUndefined()
    })
  })
})
