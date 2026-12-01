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
})

describe('selectionFor with the connector UI off', () => {
  const IN_NETWORK = AGENTS.filter(
    (a) => !['claude-desktop', 'claude-ai', 'chatgpt'].includes(a.id),
  )

  it('opens on Claude Code for no tool and for every cloud-side connector', () => {
    for (const tool of [null, 'claude', 'claude-ai', 'claude-desktop', 'chatgpt']) {
      expect(selectionFor(tool, IN_NETWORK, false).choice).toBe('claude-code')
    }
  })

  it('keeps the in-network choices', () => {
    expect(selectionFor('cursor', IN_NETWORK, false)).toEqual({ choice: 'other', other: 'cursor' })
    expect(selectionFor('cli', IN_NETWORK, false).choice).toBe('terminal')
    expect(selectionFor('claude-code', IN_NETWORK, false).choice).toBe('claude-code')
  })
})
