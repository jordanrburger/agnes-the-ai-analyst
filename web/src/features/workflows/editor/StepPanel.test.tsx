import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import type { ContractView, EditOp, EditorCatalogue } from '../types'
import type { PlacedIssue } from './problems'
import { StepPanel, type PanelTarget } from './StepPanel'

const CATALOGUE: EditorCatalogue = {
  workflow: {
    fields: [
      { key: 'goal', label: 'Goal', help: 'The one sentence.', control: 'text', required: true },
    ],
    structure: [],
    yaml_only: [
      { key: 'workflow', label: 'Workflow name' },
      { key: 'dsl', label: 'Language version' },
    ],
  },
  kinds: {
    agent: {
      label: 'Agent',
      fields: [
        {
          key: 'title',
          label: 'Title',
          help: 'The name people see.',
          control: 'text',
          required: false,
          limits: { min_length: 1, max_length: 80 },
        },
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
          label: 'What the agent may use',
          help: 'The agent only reads with these.',
          control: 'select',
          required: false,
          options: [{ value: 'linear.read_issues', label: 'Read Linear issues' }],
        },
        {
          key: 'budget.usd',
          label: 'Budget (USD)',
          help: 'The most this step may spend.',
          control: 'number',
          required: false,
        },
      ],
      structure: [],
      yaml_only: [{ key: 'retry', label: 'Retry' }],
    },
  },
  insertable: [
    { kind: 'agent', label: 'Agent', category: 'An agent', icon: 'agent', description: 'Works.' },
  ],
}

const CONTRACTS = new Map<string, ContractView>([
  [
    'linear.read_issues',
    {
      name: 'linear.read_issues',
      title: 'Read Linear issues',
      effect: 'read',
      description: 'Lists the issues of a Linear project.',
      inputs: [],
      destinations: [],
    },
  ],
])

const DEFINITION = {
  dsl: 1,
  workflow: 'support-watch',
  goal: 'Tell finance',
  bindings: { writer: { agent: 'default' }, boss: { person: 'boss@example.com' } },
  do: [
    {
      draft: {
        title: 'Draft summary',
        agent: '$bindings.writer',
        task: 'Draft it',
        tools: ['linear.read_issues'],
        budget: { usd: 9 },
        retry: { attempts: 2 },
      },
    },
  ],
}

const PLACED: PlacedIssue[] = [
  {
    id: '0',
    text: 'The step budget is at most 5 USD.',
    node: 'n:draft',
    step: 'draft',
    key: 'budget.usd',
    atField: true,
  },
]

function Harness({ apply, target }: { apply: (op: EditOp) => void; target: PanelTarget }) {
  const forms = useFormSections()
  return (
    <StepPanel
      target={target}
      editor={{ preview: { definition: DEFINITION }, revision: 0, apply }}
      catalogue={CATALOGUE}
      contracts={CONTRACTS}
      placed={PLACED}
      forms={forms}
      catalogueState="ready"
      onClose={() => {}}
    />
  )
}

describe('StepPanel', () => {
  it('builds the step’s fields from the catalogue and turns a change into a set', async () => {
    const apply = vi.fn()
    render(<Harness apply={apply} target={{ kind: 'step', name: 'draft' }} />)
    const panel = screen.getByRole('region', { name: 'Draft summary' })
    expect(within(panel).getByText('Agent, named draft')).toBeInTheDocument()
    const title = within(panel).getByRole('textbox', { name: /Title/ })
    expect(title).toHaveValue('Draft summary')
    expect(within(panel).getByRole('textbox', { name: /Task/ })).toHaveValue('Draft it')
    expect(within(panel).getByRole('combobox', { name: /Agent/ })).toHaveTextContent(
      'Writer (default)',
    )
    await waitFor(() =>
      expect(within(panel).getByText('The step budget is at most 5 USD.')).toBeVisible(),
    )
    expect(within(panel).getByText('Retry')).toBeInTheDocument()
    expect(within(panel).getByText('{"attempts":2}')).toBeInTheDocument()
    const tools = within(panel).getByRole('region', { name: 'What the agent may use' })
    expect(within(tools).getByRole('switch', { name: /Read Linear issues/ })).toBeChecked()
    expect(within(tools).getByText('Lists the issues of a Linear project.')).toBeInTheDocument()

    await userEvent.type(title, '!')
    expect(apply).toHaveBeenLastCalledWith({
      op: 'set',
      step: 'draft',
      field: 'title',
      value: 'Draft summary!',
    })
    expect(apply).toHaveBeenCalledTimes(1)
  })

  it('shows the workflow’s own fields for the start card, grouped, without what Agnes sets', () => {
    render(<Harness apply={vi.fn()} target={{ kind: 'workflow' }} />)
    const panel = screen.getByRole('region', { name: 'Workflow' })
    const about = within(panel).getByRole('region', { name: 'About' })
    expect(within(about).getByRole('textbox', { name: /Goal/ })).toHaveValue('Tell finance')
    expect(within(about).getByText('support-watch')).toBeInTheDocument()
    expect(within(panel).queryByText('Language version')).not.toBeInTheDocument()
  })

  it('keeps a job step’s params when the job list loads after the panel opens', async () => {
    const apply = vi.fn()
    const catalogue: EditorCatalogue = {
      ...CATALOGUE,
      kinds: {
        call: {
          label: 'Action',
          fields: [{ key: 'input', label: 'Inputs', help: '', control: 'inputs', required: false }],
          structure: [],
          yaml_only: [],
        },
      },
    }
    const contract = {
      name: 'app.run_job',
      title: 'Run a job of an app',
      effect: 'write',
      inputs: [
        { name: 'app', label: 'App', help: '', control: 'service_app', required: true },
        { name: 'job', label: 'Job', help: '', control: 'service_job', required: true },
        { name: 'params', label: 'Params', help: '', control: 'job_params', required: false },
      ],
      destinations: [],
    } as unknown as ContractView
    const definition = {
      dsl: 1,
      workflow: 'sync',
      do: [
        {
          sync: {
            call: 'app.run_job',
            input: { app: 'demo', job: 'sync', params: { mode: 'delta', dry_run: true } },
          },
        },
      ],
    }
    const schema = {
      type: 'object',
      properties: {
        mode: { type: 'string', enum: ['full', 'delta'] },
        dry_run: { type: 'boolean' },
      },
      required: [],
    }
    const jobs = (loaded: boolean) => ({
      apps: [{ slug: 'demo', name: 'Demo', account: 'svc' }],
      jobs: loaded ? [{ name: 'sync', ownSchedule: false, params: schema }] : [],
      loading: !loaded,
      grant: () => 'Granted to this workflow.',
      appHelp: (help: string) => help,
    })
    function JobHarness({ loaded }: { loaded: boolean }) {
      const forms = useFormSections()
      return (
        <StepPanel
          target={{ kind: 'step', name: 'sync' }}
          editor={{ preview: { definition }, revision: 0, apply }}
          catalogue={catalogue}
          contracts={new Map([[contract.name, contract]])}
          placed={[]}
          forms={forms}
          catalogueState="ready"
          onClose={() => {}}
          instance
          appJobs={jobs(loaded)}
        />
      )
    }
    const { rerender } = render(<JobHarness loaded={false} />)
    rerender(<JobHarness loaded />)
    await waitFor(() =>
      expect(screen.getByRole('combobox', { name: /Mode/ })).toHaveTextContent('delta'),
    )
    expect(screen.getByRole('combobox', { name: /Dry run/ })).toHaveTextContent('Yes')
    expect(apply).not.toHaveBeenCalled()
  })
})
