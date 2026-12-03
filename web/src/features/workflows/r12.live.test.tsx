import { readFileSync } from 'node:fs'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { OverflowMenu } from '../../patterns'
import { bindingOptions } from './editor/fields'
import { usesFromGroups, valueGroups, type EditScope } from './editor/ValuePicker'
import { diagramModel } from './diagram'
import { momentWhen, answeredNotOk, runMenu } from './RunStrip'
import { overlayStatuses } from './RunOverlay'
import { NOT_ANSWERED, pathFacts } from './runs'
import { decisionOf, personDecisionAnswer, taskFields } from './taskAnswer'
import { TaskAnswerForm } from './TaskAnswerForm'
import type { Definition, RunStep, WorkflowRun, WorkflowTask } from './types'

const run = (index: number): WorkflowRun =>
  ({
    id: `wfr_${index}`,
    mode: 'live',
    state: 'succeeded',
    started_at: `2026-12-01T${String(index).padStart(2, '0')}:00:00Z`,
    created_at: `2026-12-01T${String(index).padStart(2, '0')}:00:00Z`,
    definition_version: 1,
  }) as unknown as WorkflowRun

const css = (path: string): string => readFileSync(new URL(path, import.meta.url), 'utf8')

describe('the run picker with many runs', () => {
  it('keeps All runs in the footer, outside the scrolling list, and caps the list inside the menu', async () => {
    const items = runMenu(
      {
        runs: Array.from({ length: 12 }, (_, index) => run(index + 1)),
        runHref: (id) => `/r/${id}`,
        allRunsHref: '/all',
      },
      'wfr_1',
      new Date('2026-12-02T10:00:00Z'),
    )
    render(
      <OverflowMenu
        label="Show another run"
        items={items.slice(0, -1)}
        footer={{ label: 'All runs', href: '/all' }}
        open
      />,
    )
    const menu = await screen.findByRole('menu')
    const list = menu.querySelector<HTMLElement>('[data-menu-list]')
    expect(list).not.toBeNull()
    expect(list?.querySelectorAll('[role="menuitem"]').length).toBeGreaterThanOrEqual(10)
    const all = screen.getByRole('menuitem', { name: 'All runs' })
    expect(menu.contains(all)).toBe(true)
    expect(list?.contains(all)).toBe(false)
    expect(list?.style.overflowY).toBe('auto')
    expect(list?.style.maxHeight).toContain('24rem')
    expect(list?.style.maxHeight).toContain('4.5rem')
    expect(menu.style.overflow).toBe('hidden')
  })
})

describe('the zoom controls and the docked save bar', () => {
  it('give the zoom buttons an opaque background and clear the voice button', () => {
    const flow = css('../../patterns/FlowDiagram.css')
    expect(flow).toMatch(/\.flow-diagram__zoom button\s*{[^}]*background: var\(--ds-surface\)/)
    expect(flow).toMatch(/\.flow-diagram__zoom\s*{[^}]*var\(--voice-mode-room, 0px\)/)
  })

  it('sticks the docked panel footer to the bottom', () => {
    const patterns = css('../../patterns/patterns.css')
    expect(patterns).toMatch(/\.side-panel--docked__footer\s*{\s*position: sticky;\s*bottom: 0;/)
  })
})

describe('a rejected final approval', () => {
  it('is named by the button word the person pressed', () => {
    const step = (decision: string) => [
      {
        state: 'succeeded',
        step_path: 'ask',
        branch: '',
        iteration: 0,
        output: { decision },
      },
    ]
    expect(answeredNotOk(step('Reject: no match'))).toBe(
      'Rejected at Ask: no match, the run went on',
    )
    expect(answeredNotOk(step('Not OK: no match'))).toBe('Not OK at Ask, the run went on')
  })
})

describe('an answered person step', () => {
  it('shows the button words, not raw values', () => {
    expect(personDecisionAnswer({ decision: 'redo' })).toEqual({ verdict: 'Redo', note: null })
    expect(personDecisionAnswer({ note: 'Fine', pass_on: true })).toEqual({
      verdict: 'Approve',
      note: 'Fine',
    })
    expect(personDecisionAnswer({ pass_on: false })).toEqual({ verdict: 'Reject', note: null })
    expect(personDecisionAnswer({ rows: [1], more: [2], x: 1 })).toBeNull()
  })
})

describe('the note above Approve and Reject', () => {
  const task = {
    id: 'wht_1',
    step: 'approve_reply',
    task: 'Check the reply.',
    answer_schema: {
      type: 'object',
      properties: {
        approved: { type: 'boolean' },
        final_reply: { type: 'string', title: 'Reply to the customer' },
      },
      required: ['approved'],
    },
    created_at: '2026-12-01T09:00:00Z',
    expires_at: '2026-12-02T09:00:00Z',
    test_run: false,
  } as unknown as WorkflowTask

  it('is labelled by the schema field', async () => {
    expect(decisionOf(taskFields(task.answer_schema), task.step)?.noteLabel).toBe(
      'Reply to the customer',
    )
    render(
      <TaskAnswerForm task={task} busy={false} problem={undefined} onAnswer={() => undefined} />,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add a note' }))
    expect(screen.getByLabelText('Reply to the customer (optional)')).toBeTruthy()
  })

  it('says the answer ends the run on the last step, and goes on otherwise', () => {
    const named = {
      ...task,
      step: 'approve_reply',
      answer_schema: {
        type: 'object',
        properties: { answer: { type: 'string' } },
        required: ['answer'],
      },
    } as unknown as WorkflowTask
    const { rerender } = render(
      <TaskAnswerForm
        task={named}
        busy={false}
        problem={undefined}
        final
        onAnswer={() => undefined}
      />,
    )
    expect(screen.getByText('Your answer ends the run.')).toBeTruthy()
    rerender(
      <TaskAnswerForm task={named} busy={false} problem={undefined} onAnswer={() => undefined} />,
    )
    expect(screen.getByText(/goes to the next step/)).toBeTruthy()
  })
})

describe('the Uses line', () => {
  it('names the source step once, then its fields', () => {
    const scope = {
      steps: [{ name: 'read', fields: ['customer', 'car'] }],
      loop: [],
      bindings: [],
      run: [],
      rework: false,
    } as unknown as EditScope
    const groups = valueGroups(scope, new Map([['read', 'Support desk: read ticket']]))
    expect(usesFromGroups('$read.output.customer and $read.output.car', groups)).toEqual([
      'Support desk: read ticket: customer, car',
    ])
  })
})

describe('an agent binding in Step settings', () => {
  it('is named by the agent first, as the card header names it', () => {
    const definition = {
      bindings: { assistant: { agent: 'default' } },
    } as unknown as Definition
    expect(bindingOptions(definition, ['agent'])[0]?.label).toBe('Default (assistant)')
  })
})

describe('dates in handoffs and the picker', () => {
  const now = new Date('2026-12-02T10:00:00Z')

  it('names a day six or more days back by its date, never by a weekday that reads as today', () => {
    expect(momentWhen('2026-11-25T18:47:00Z', now)).not.toMatch(/Wed/)
    expect(momentWhen('2026-11-23T11:06:00Z', now)).not.toMatch(/Mon/)
    expect(momentWhen('2026-12-01T11:06:00Z', now)).toMatch(/Tue/)
  })
})

describe('a stopped test run', () => {
  it('lists a step it never answered apart from the steps that ran', () => {
    const paths = {
      mode: 'test',
      exercised: ['read', 'ask'],
      not_exercised: [],
      simulated_writes: [],
      seeded: [],
      deduped: [],
    } as never
    const facts = pathFacts(paths, undefined, ['read', 'ask'], ['ask'])
    expect(facts).toEqual([
      { label: 'Ran', value: 'Read' },
      { label: NOT_ANSWERED, value: 'Ask' },
    ])
  })
})

describe('the end a run reached through the otherwise outcome', () => {
  it('is drawn as reached once the run finished there', () => {
    const definition: Definition = {
      workflow: 'w',
      trigger: { manual: {} },
      do: [
        {
          check: {
            switch: [
              { big: { when: '${ 1 > 2 }', do: [{ fix: { agent: 'x' } }] } },
              { rest: { default: 'end' } },
            ],
          },
        },
      ],
    } as unknown as Definition
    const model = diagramModel(definition)
    const end = model.nodes.find((node) => node.shape === 'end')
    if (!end) return
    const steps = [
      {
        id: 's1',
        run_id: 'r',
        step_path: 'check',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        attempts: 1,
        max_attempts: 1,
        decision: { case: 'none' },
        output: null,
        started_at: '2026-12-01T09:00:00Z',
        finished_at: '2026-12-01T09:00:01Z',
      },
    ] as unknown as RunStep[]
    const done = overlayStatuses(model, steps, true)
    expect(done[end.id]?.tone).toBe('ready')
    const open = overlayStatuses(model, steps, false)
    expect(open[end.id]).toBeUndefined()
  })
})
