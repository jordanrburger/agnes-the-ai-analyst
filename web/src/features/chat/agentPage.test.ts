import { describe, expect, it, vi } from 'vitest'
import type { AgentMenuActions } from '../agent-conversation/host'
import type { AgentIndexRow } from '../agents-list/model'
import { agentPageMenu } from './agentPage'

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

const actions = (): AgentMenuActions => ({
  share: vi.fn(),
  changeLook: vi.fn(),
  saveTemplate: vi.fn(),
  duplicate: vi.fn(),
  remove: vi.fn(),
})

const labels = (agent: AgentIndexRow) => agentPageMenu(agent, actions()).map((i) => i.label)

describe('agentPageMenu', () => {
  it.each([
    ['the owner', OWNED, ['Share…', 'Edit agent', 'Save as template…', 'Duplicate', 'Delete…']],
    ['someone it is shared with', RECEIVED, ['Duplicate']],
    ['the default agent', DEFAULT, []],
    [
      'the owner of their personal agent',
      PERSONAL,
      ['Artifact watching', 'Edit agent', 'Save as template…', 'Duplicate', 'Delete…'],
    ],
  ])('offers %s the actions they may take', (_who, agent, expected) => {
    expect(labels(agent)).toEqual(expected)
  })

  it('asks the agents page to share and links the builder by the agent', () => {
    const asked = actions()
    const menu = agentPageMenu(OWNED, asked)
    menu[0]!.onSelect!()
    expect(asked.share).toHaveBeenCalled()
    expect(menu.find((i) => i.label === 'Edit agent')?.href).toContain('a1')
  })
})
