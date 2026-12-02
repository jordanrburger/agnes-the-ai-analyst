import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ToolsNote } from './ToolsNote'
import { isToolsNoteDismissed, rememberToolsNoteDismissed, toolsSummary } from './toolsSummary'
import type { ToolsSnapshot } from './useChatSession'

const limited = (source: string, code: string, name = `${source}_tool`) => ({
  tool_id: `${source}.${name}`,
  name,
  source_id: source.toLowerCase(),
  source_name: source,
  code,
  message: `${code} message`,
  remedy: null,
})

const snap = (over: Partial<ToolsSnapshot> = {}): ToolsSnapshot => ({
  agent_id: 'agent-1',
  tools_check: 'ok',
  tools_label: null,
  tools_unavailable: [],
  tools_limited: [],
  tools_hidden_unavailable: 0,
  tools_scope: 'selected',
  ...over,
})

describe('toolsSummary', () => {
  it('never warns for the default agent, whatever the check found', () => {
    const many = snap({ tools_limited: [limited('Slack', 'credential_missing')] })
    expect(toolsSummary(many, true)).toBeNull()
    expect(toolsSummary(snap({ tools_check: 'failed' }), true)).toBeNull()
  })

  it('never warns for an agent that uses every connection', () => {
    expect(
      toolsSummary(
        snap({ tools_scope: 'all', tools_limited: [limited('Slack', 'credential_missing')] }),
        false,
      ),
    ).toBeNull()
  })

  it('ignores admin write policy and approval the person cannot change', () => {
    expect(
      toolsSummary(
        snap({
          tools_limited: [
            limited('Linear', 'mutating_not_allowed'),
            limited('Gmail', 'mutating_not_allowed_for_you'),
            limited('Slack', 'approval_required'),
          ],
        }),
        false,
      ),
    ).toBeNull()
  })

  it('names one unconnected service and links straight to it', () => {
    const summary = toolsSummary(
      snap({
        tools_limited: [
          limited('Slack', 'credential_missing', 'read'),
          limited('Slack', 'credential_missing', 'search'),
          limited('Linear', 'mutating_not_allowed'),
        ],
      }),
      false,
    )
    expect(summary?.text).toBe('Slack isn’t connected yet')
    expect(summary?.link).toEqual({
      label: 'Connect',
      href: '/settings/connections?source=slack',
      target: '_top',
    })
    expect(summary?.connectSource).toBe('slack')
    expect(summary?.details).not.toContain('mutating_not_allowed')
  })

  it('still leads with the service to connect when other tools are limited too', () => {
    const summary = toolsSummary(
      snap({
        tools_limited: [
          limited('Slack', 'credential_missing'),
          limited('Runner', 'sign_in_unavailable'),
        ],
        tools_hidden_unavailable: 1,
      }),
      false,
    )
    expect(summary?.text).toBe(
      'Slack isn’t connected yet, and some other tools aren’t available to you',
    )
    expect(summary?.link?.label).toBe('Connect')
  })

  it('names two services, then counts the rest', () => {
    const two = toolsSummary(
      snap({
        tools_limited: [
          limited('Slack', 'credential_missing'),
          limited('GitHub', 'credential_missing'),
        ],
      }),
      false,
    )
    expect(two?.text).toBe('Slack and GitHub aren’t connected yet')
    expect(two?.link?.href).toBe('/settings/connections')
    expect(two?.connectSource).toBeNull()
    const four = toolsSummary(
      snap({
        tools_limited: ['Slack', 'GitHub', 'Linear', 'Gmail'].map((s) =>
          limited(s, 'credential_missing'),
        ),
      }),
      false,
    )
    expect(four?.text).toBe('Slack, GitHub and 2 more aren’t connected yet')
  })

  it('sends tools the agent cannot get to the agent’s details', () => {
    const summary = toolsSummary(
      snap({
        tools_unavailable: [
          {
            tool_id: null,
            name: null,
            source_id: 'crm',
            source_name: 'CRM',
            reason: 'no_grant_for_you',
            detail: 'Your groups have no grant on this tool.',
          },
        ],
      }),
      false,
    )
    expect(summary?.text).toBe('Some of this agent’s tools aren’t available to you')
    expect(summary?.link).toEqual({
      label: 'Details',
      href: '/agents?open=agent-1',
      target: '_top',
    })
  })

  it('says when the check itself failed, without a link', () => {
    const summary = toolsSummary(snap({ tools_check: 'failed' }), false)
    expect(summary?.text).toBe('Couldn’t check which tools this agent can use')
    expect(summary?.link).toBeNull()
  })
})

describe('dismissal memory', () => {
  beforeEach(() => localStorage.clear())

  const slackAndGitHub = {
    agent: 'agent-1',
    problems: ['github:credential_missing', 'slack:credential_missing'],
  }

  it('stays dismissed while what is left is part of what was dismissed', () => {
    rememberToolsNoteDismissed(slackAndGitHub)
    expect(isToolsNoteDismissed(slackAndGitHub)).toBe(true)
    expect(
      isToolsNoteDismissed({ agent: 'agent-1', problems: ['github:credential_missing'] }),
    ).toBe(true)
  })

  it('comes back when something new breaks, or for another agent', () => {
    rememberToolsNoteDismissed(slackAndGitHub)
    expect(
      isToolsNoteDismissed({
        agent: 'agent-1',
        problems: ['gmail:credential_missing', 'slack:credential_missing'],
      }),
    ).toBe(false)
    expect(isToolsNoteDismissed({ ...slackAndGitHub, agent: 'agent-2' })).toBe(false)
  })

  it('remembers a failed check for the day only', () => {
    const failed = toolsSummary(snap({ tools_check: 'failed' }), false)
    expect(failed?.problems[0]).toMatch(/^failed:\d{4}-\d{2}-\d{2}$/)
  })
})

describe('ToolsNote', () => {
  beforeEach(() => localStorage.clear())

  const slackOnly = snap({ tools_limited: [limited('Slack', 'credential_missing')] })

  it('renders nothing for the default agent', () => {
    const { container } = render(<ToolsNote snapshot={slackOnly} isDefaultAgent />)
    expect(container).toBeEmptyDOMElement()
  })

  it('stays dismissed in the next conversation with the same agent until something new breaks', () => {
    const first = render(<ToolsNote snapshot={slackOnly} isDefaultAgent={false} />)
    expect(screen.getByText('Slack isn’t connected yet')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss the tool warning' }))
    expect(screen.queryByText('Slack isn’t connected yet')).not.toBeInTheDocument()
    first.unmount()

    const next = render(<ToolsNote snapshot={slackOnly} isDefaultAgent={false} />)
    expect(screen.queryByText('Slack isn’t connected yet')).not.toBeInTheDocument()
    next.unmount()

    render(
      <ToolsNote
        snapshot={snap({
          tools_limited: [
            limited('Slack', 'credential_missing'),
            limited('GitHub', 'credential_missing'),
          ],
        })}
        isDefaultAgent={false}
      />,
    )
    expect(screen.getByText('Slack and GitHub aren’t connected yet')).toBeInTheDocument()
  })

  it('signs in to the one named service from the line itself', () => {
    const onConnect = vi.fn()
    render(<ToolsNote snapshot={slackOnly} isDefaultAgent={false} onConnect={onConnect} />)
    fireEvent.click(screen.getByRole('button', { name: 'Connect' }))
    expect(onConnect).toHaveBeenCalledWith('slack', '/settings/connections?source=slack')
  })

  it('links several services to the Connections page instead', () => {
    const onConnect = vi.fn()
    render(
      <ToolsNote
        snapshot={snap({
          tools_limited: [
            limited('Slack', 'credential_missing'),
            limited('GitHub', 'credential_missing'),
          ],
        })}
        isDefaultAgent={false}
        onConnect={onConnect}
      />,
    )
    expect(screen.getByRole('link', { name: 'Connect' })).toHaveAttribute(
      'href',
      '/settings/connections',
    )
  })
})
