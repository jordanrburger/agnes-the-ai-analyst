import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AgentIndexRow } from '../agents-list/model'
import { AGENT_PANEL_BUTTON_ID } from './AgentPanelButton'
import { agentPageMenu, useAgentPage } from './useAgentPage'

const OWNED = {
  id: 'a1',
  name: 'Account brief',
  mine: true,
  editable: true,
  deletable: true,
  is_default: false,
  ownership: {
    kind: 'mine',
    owner_name: null,
    owner_active: true,
    via_groups: [],
    via_everyone: false,
  },
} as unknown as AgentIndexRow

const RECEIVED = {
  ...OWNED,
  mine: false,
  editable: false,
  deletable: false,
  ownership: {
    kind: 'shared',
    owner_name: 'Finn Okafor',
    owner_active: true,
    via_groups: ['Sales'],
    via_everyone: false,
  },
} as unknown as AgentIndexRow

const DEFAULT = { ...OWNED, is_default: true } as unknown as AgentIndexRow

const PERSONAL = { ...OWNED, personal_agent: true } as unknown as AgentIndexRow

const labels = (agent: AgentIndexRow) => agentPageMenu(agent, vi.fn(), vi.fn()).map((i) => i.label)

describe('agentPageMenu', () => {
  it.each([
    ['the owner', OWNED, ['Share…', 'Edit agent', 'Save as template…', 'Duplicate', 'Delete…']],
    ['someone it is shared with', RECEIVED, ['Duplicate']],
    ['the default agent', DEFAULT, []],
    [
      'the owner of their personal agent',
      PERSONAL,
      ['Agent settings', 'Edit agent', 'Save as template…', 'Duplicate', 'Delete…'],
    ],
  ])('offers %s the actions they may take', (_who, agent, expected) => {
    expect(labels(agent)).toEqual(expected)
  })

  it('asks the agents page to share, naming the agent', () => {
    const tell = vi.fn()
    agentPageMenu(OWNED, tell, vi.fn())[0]!.onSelect!()
    expect(tell).toHaveBeenCalledWith({ type: 'agnes:agent-share', agentId: 'a1' })
  })

  it('opens the builder in the page, not inside the chat frame', () => {
    const goTo = vi.fn()
    agentPageMenu(OWNED, vi.fn(), goTo).find((i) => i.label === 'Edit agent')!.onSelect!()
    expect(goTo).toHaveBeenCalledWith(expect.stringContaining('a1'))
  })
})

describe('useAgentPage', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('focuses the agent panel button when the Agents page hands focus back', () => {
    const parent = { postMessage: vi.fn() } as unknown as Window
    vi.spyOn(window, 'parent', 'get').mockReturnValue(parent)
    document.body.innerHTML = `<button id="${AGENT_PANEL_BUTTON_ID}">Agent panel</button>`
    renderHook(() => useAgentPage(true))
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes:agent-panel-focus' },
          origin: window.location.origin,
          source: parent,
        }),
      )
    })
    expect(document.activeElement?.id).toBe(AGENT_PANEL_BUTTON_ID)
  })
})
