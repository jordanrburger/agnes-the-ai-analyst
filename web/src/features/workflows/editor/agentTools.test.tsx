import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { useFormSections } from '../../../patterns/FormPage'
import { diagramModel } from '../diagram'
import type { ContractView, EditorField } from '../types'
import { toolGaps, toolIssues, type ProviderConnections } from './agentTools'
import { fieldControls } from './fields'

const TOOLS: EditorField = {
  key: 'tools',
  label: 'What the agent may use',
  help: 'The agent only reads with these.',
  control: 'select',
  required: false,
  options: [
    { value: 'linear.read_comments', label: 'Read Linear comments', group: 'Linear' },
    { value: 'slack.read_messages', label: 'Read Slack messages', group: 'Slack' },
  ],
}

function contract(name: string, provider: string, service: string, icon: string): ContractView {
  return {
    name,
    title: name,
    provider,
    credential_source: 'owner_connection',
    service,
    service_icon: icon,
    effect: 'read',
    inputs: [],
    destinations: [],
  } as ContractView
}

const CONTRACTS = new Map([
  ['linear.read_comments', contract('linear.read_comments', 'linear', 'Linear', 'linear')],
  ['slack.read_messages', contract('slack.read_messages', 'slack', 'Slack', 'slack')],
])

const PROVIDERS = ['linear', 'slack']

function definitionWith(bindings: Record<string, unknown>, tools: string[]) {
  return {
    dsl: 1,
    workflow: 'w',
    bindings: { writer: { agent: 'default' }, ...bindings },
    do: [{ look: { agent: '$bindings.writer', tools } }],
  }
}

function gapsFor(
  definition: ReturnType<typeof definitionWith>,
  states: ProviderConnections | undefined,
  tools?: Parameters<typeof toolGaps>[3],
) {
  return toolGaps(PROVIDERS, CONTRACTS, definition, tools, states)
}

describe('what the agent may use, by system', () => {
  it('groups the tools by system with the icon of the system', () => {
    const body = { agent: '$bindings.writer', tools: ['linear.read_comments'] }
    const [control] = fieldControls(TOOLS, body, {
      definition: definitionWith({ linear: { connection: 'lin' } }, []),
      contracts: CONTRACTS,
      problems: () => [],
    })
    expect(control!.fields.map((field) => [field.kind, field.label])).toEqual([
      ['custom', 'Linear'],
      ['toggle', 'Read Linear comments'],
      ['custom', 'Slack'],
      ['toggle', 'Read Slack messages'],
    ])
    expect(control!.read(body)).toEqual({
      'tools-0': true,
      'tools-1': false,
    })
  })

  it('greys a system without a connection and lets nothing in it be turned on', () => {
    const definition = definitionWith({}, [])
    const gaps = gapsFor(definition, new Map([['slack', 'missing']]))
    const body = { agent: '$bindings.writer', tools: ['linear.read_comments'] }
    const [control] = fieldControls(TOOLS, body, {
      definition,
      contracts: CONTRACTS,
      problems: () => [],
      toolGaps: gaps,
    })
    expect(control!.fields.filter((field) => field.kind === 'toggle').map((f) => f.label)).toEqual([
      'Read Linear comments',
    ])
    expect(gaps.get('slack')).toMatchObject({ blocking: true, fixes: ['binding', 'connections'] })
    expect(gaps.has('linear')).toBe(false)
  })

  it('keeps a turned-on tool of a system that cannot be used visible and blocks the save', () => {
    const definition = definitionWith({}, ['slack.read_messages'])
    const gaps = gapsFor(definition, new Map([['slack', 'missing']]))
    const model = diagramModel(definition, { edit: true })
    const steps = new Map([['look', definition.do[0]!.look as Record<string, unknown>]])
    const issues = toolIssues(model, steps, CONTRACTS, gaps)
    expect(issues).toHaveLength(1)
    expect(issues[0]).toMatchObject({ code: 'agent_tool_unusable' })
    expect(issues[0]!.path.endsWith('.tools')).toBe(true)
    expect(issues[0]!.message).toContain('not connected to Slack')
    const body = steps.get('look')!
    const [control] = fieldControls(TOOLS, body, {
      definition,
      contracts: CONTRACTS,
      problems: () => [issues[0]!.message],
      toolGaps: gaps,
    })
    const toggles = control!.fields.filter((field) => field.kind === 'toggle')
    expect(toggles.map((field) => field.label)).toEqual([
      'Read Linear comments',
      'Read Slack messages',
    ])
    expect(toggles[0]).toMatchObject({ problems: [issues[0]!.message] })
    expect(control!.read(body)).toMatchObject({ 'tools-1': true })
    expect(
      toolIssues(
        model,
        new Map([['look', { agent: '$bindings.writer', tools: [] }]]),
        CONTRACTS,
        gaps,
      ),
    ).toEqual([])
  })

  it('blocks a tool whose binding points at a connection nobody can use', () => {
    const definition = definitionWith({ slack: { connection: 'gone' } }, ['slack.read_messages'])
    const tools = new Map([
      [
        'slack',
        {
          binding: 'slack',
          connection: 'gone',
          state: 'hidden' as const,
          personalLogin: false,
          tools: [],
        },
      ],
    ])
    const gaps = gapsFor(definition, undefined, tools)
    expect(gaps.get('slack')).toMatchObject({ blocking: true, fixes: ['connections'] })
    expect(gaps.get('slack')!.note).toBe(
      'The Slack connection of this workflow is not one you can use.',
    )
  })

  it('does not block on a connection that is still loading or could not be asked', () => {
    const definition = definitionWith({}, ['slack.read_messages'])
    expect(gapsFor(definition, new Map([['slack', 'loading']])).size).toBe(0)
    expect(gapsFor(definition, new Map([['slack', 'failed']])).size).toBe(0)
    expect(gapsFor(definition, new Map([['slack', 'ready']])).size).toBe(0)
  })

  it('puts the notes of a connection binding inside its group', () => {
    const shared = new Map([
      [
        'crm',
        {
          binding: 'crm',
          connection: 'crm-source',
          state: 'ready' as const,
          personalLogin: false,
          tools: [{ name: 'search', description: '', schema: {}, readOnly: true, mayCall: true }],
        },
      ],
    ])
    const [control] = fieldControls(
      TOOLS,
      {},
      {
        definition: definitionWith({ crm: { connection: 'crm-source' } }, []),
        contracts: CONTRACTS,
        problems: () => [],
        connectionTools: shared,
      },
    )
    expect(control!.fields.map((field) => field.label)).toContain('Tools of Crm')
    expect(control!.fields.some((field) => field.kind === 'readonly')).toBe(false)
    expect(control!.fields.some((field) => field.label === 'search of Crm')).toBe(false)
  })

  it('offers to add the binding named after the system, and Connections', async () => {
    const definition = definitionWith({}, [])
    const gaps = gapsFor(definition, new Map([['slack', 'missing']]))
    const create = vi.fn()
    const bindings = {
      kinds: ['connection'],
      create,
      put: vi.fn(),
      change: vi.fn(),
      add: vi.fn(),
      remove: vi.fn(),
    }
    const [control] = fieldControls(
      TOOLS,
      {},
      {
        definition,
        contracts: CONTRACTS,
        problems: () => [],
        toolGaps: gaps,
        bindings,
      },
    )
    function Form() {
      const forms = useFormSections()
      return forms.body(
        {
          id: 'tools',
          title: 'Tools',
          fields: control!.fields,
          values: {},
          hideSubmit: true,
          onSubmit: async () => {},
        },
        'tools-form',
      )
    }
    render(<Form />)
    const group = screen.getByRole('group', { name: 'Slack' })
    expect(group).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('group', { name: 'Linear' })).not.toHaveAttribute('aria-disabled')
    expect(group).toHaveTextContent(
      'Not connected. Add a Slack connection to this workflow to let the agent read Slack.',
    )
    expect(group).toHaveTextContent('Cannot be turned on yet: Read Slack messages.')
    expect(screen.getByRole('link', { name: /Open Connections/ })).toHaveAttribute(
      'href',
      '/settings/connections',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add a binding…' }))
    expect(create).toHaveBeenCalledWith(['connection'], expect.any(Function), 'slack')
    expect(screen.queryByRole('switch', { name: /Slack/ })).toBeNull()
    expect(screen.getByRole('switch', { name: /Linear/ })).toBeInTheDocument()
  })
})
