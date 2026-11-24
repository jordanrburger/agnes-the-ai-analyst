import { describe, expect, it } from 'vitest'
import type { HomeAgent } from '../home/api'
import { otherTools, selectionFor } from './tools'

function agent(id: string, guide = true): HomeAgent {
  return {
    id,
    label: id,
    capability: 'connector',
    hint: '',
    icon_url: null,
    connect_guide: guide,
  }
}

const AGENTS = [
  agent('claude-code'),
  agent('codex'),
  agent('cursor'),
  agent('vscode-copilot'),
  agent('claude-desktop'),
  agent('claude-ai'),
  agent('chatgpt'),
  agent('gemini-cli', false),
]

describe('otherTools', () => {
  it('lists the guided tools that are not Claude or Claude Code', () => {
    expect(otherTools(AGENTS).map((a) => a.id)).toEqual([
      'codex',
      'cursor',
      'vscode-copilot',
      'chatgpt',
    ])
  })
})

describe('selectionFor', () => {
  it('opens on Claude without a tool', () => {
    expect(selectionFor(null, AGENTS, true).choice).toBe('claude')
  })

  it('maps both Claude surfaces to Claude', () => {
    expect(selectionFor('claude-ai', AGENTS, true).choice).toBe('claude')
    expect(selectionFor('claude-desktop', AGENTS, true).choice).toBe('claude')
  })

  it('maps claude-code and cli to their own choices', () => {
    expect(selectionFor('claude-code', AGENTS, true).choice).toBe('claude-code')
    expect(selectionFor('cli', AGENTS, true).choice).toBe('terminal')
  })

  it('selects another guided tool under Other tools', () => {
    expect(selectionFor('cursor', AGENTS, true)).toEqual({ choice: 'other', other: 'cursor' })
  })

  it('ignores an unknown tool', () => {
    expect(selectionFor('nope', AGENTS, true).choice).toBe('claude')
  })

  it('shows only the terminal when the connector UI is off', () => {
    expect(selectionFor('cursor', AGENTS, false).choice).toBe('terminal')
  })
})
