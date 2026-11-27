import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import { triggerText } from '../present'
import type { ContractView, EditorCatalogue } from '../types'
import { StepPanel, type PanelTarget } from './StepPanel'

const CATALOGUE: EditorCatalogue = {
  workflow: {
    fields: [
      { key: 'goal', label: 'Goal', help: 'The one sentence.', control: 'text', required: true },
      {
        key: 'trigger',
        label: 'Starts',
        help: 'How a run starts.',
        control: 'trigger',
        required: false,
        options: [
          { value: 'manual', label: 'By hand' },
          { value: 'schedule', label: 'On a schedule' },
        ],
      },
    ],
    structure: [],
    yaml_only: [],
  },
  kinds: {
    agent: {
      label: 'Agent',
      fields: [
        { key: 'title', label: 'Title', help: 'The name.', control: 'text', required: false },
        {
          key: 'agent',
          label: 'Agent',
          help: 'The agent that does this step.',
          control: 'binding',
          required: true,
          binding_kinds: ['agent'],
        },
        {
          key: 'task',
          label: 'Task',
          help: 'What the agent does.',
          control: 'text_with_refs',
          required: false,
        },
        {
          key: 'tools',
          label: 'Tools',
          help: 'What it may read.',
          control: 'select',
          required: false,
          options: [
            { value: 'linear.read_comments', label: 'Read Linear comments' },
            { value: 'slack.read', label: 'Read Slack' },
          ],
        },
        {
          key: 'budget.usd',
          label: 'Budget (USD)',
          help: 'The most it may spend.',
          control: 'number',
          required: false,
        },
      ],
      structure: [],
      yaml_only: [{ key: 'retry', label: 'Retry' }],
    },
  },
  insertable: [
    {
      kind: 'agent',
      label: 'Agent',
      category: 'An agent does a task',
      icon: 'agent',
      description: 'An agent works on a task.',
    },
  ],
}

const DEFINITION = {
  workflow: 'support-watch',
  goal: 'Tell finance',
  trigger: { schedule: 'every 3h' },
  bindings: { writer: { agent: 'default' } },
  do: [
    {
      draft: {
        title: 'Draft summary',
        agent: '$bindings.writer',
        task: 'Draft it',
        tools: ['linear.read_comments'],
        budget: { usd: 9 },
        retry: { attempts: 2 },
      },
    },
  ],
}

function Harness({ target }: { target: PanelTarget }) {
  const forms = useFormSections()
  return (
    <StepPanel
      target={target}
      editor={{ preview: { definition: DEFINITION }, revision: 0, apply: vi.fn() }}
      catalogue={CATALOGUE}
      contracts={new Map<string, ContractView>()}
      placed={[]}
      forms={forms}
      catalogueState="ready"
      onClose={() => {}}
      readOnly
    />
  )
}

describe('A read-only step panel', () => {
  it('shows each field as its value, with no control to change it', () => {
    render(<Harness target={{ kind: 'step', name: 'draft' }} />)
    const panel = screen.getByRole('region', { name: 'Draft summary' })
    expect(within(panel).queryAllByRole('textbox')).toHaveLength(0)
    expect(within(panel).queryAllByRole('combobox')).toHaveLength(0)
    expect(within(panel).queryAllByRole('checkbox')).toHaveLength(0)
    expect(within(panel).queryAllByRole('switch')).toHaveLength(0)
    const value = (label: string) =>
      within(within(panel).getByRole('group', { name: label })).getByText(/./, {
        selector: '.form-page__readonly-value, .form-page__readonly-value *',
      })
    expect(value('Title')).toHaveTextContent('Draft summary')
    expect(value('Agent')).toHaveTextContent('Writer (default)')
    expect(value('Task')).toHaveTextContent('Draft it')
    expect(within(panel).getByText(/Read Linear comments/)).toBeInTheDocument()
    expect(within(panel).queryByRole('checkbox')).toBeNull()
    expect(value('Budget (USD)')).toHaveTextContent('9')
    expect(value('Retry')).toHaveTextContent('{"attempts":2}')
    expect(within(panel).queryByText('The agent that does this step.')).toBeNull()
    expect(within(panel).queryByRole('button', { name: /designer/i })).toBeNull()
  })

  it('shows the workflow’s own settings and how it starts in words', () => {
    const { unmount } = render(<Harness target={{ kind: 'settings' }} />)
    const panel = screen.getByRole('region', { name: 'Workflow settings' })
    expect(within(panel).queryAllByRole('textbox')).toHaveLength(0)
    expect(within(panel).getByRole('group', { name: 'Goal' })).toHaveTextContent('Tell finance')
    unmount()
    render(<Harness target={{ kind: 'start' }} />)
    const start = screen.getByRole('region', { name: 'Starts' })
    expect(within(start).getByRole('group', { name: 'Starts' })).toHaveTextContent(
      triggerText(DEFINITION),
    )
  })
})
