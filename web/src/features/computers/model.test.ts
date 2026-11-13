import { describe, expect, it } from 'vitest'
import {
  capacityLine,
  computerOfAgent,
  computerStatus,
  crumbs,
  handControl,
  hasNoBrowser,
  parentPath,
  screenLine,
  screenSrc,
  type Computer,
} from './model'

describe('computerStatus', () => {
  it('maps every status to one word and tone', () => {
    expect(computerStatus({ status: 'running' })).toEqual({ tone: 'ready', label: 'Running' })
    expect(computerStatus({ status: 'starting' })).toEqual({ tone: 'running', label: 'Starting' })
    expect(computerStatus({ status: 'hibernated' })).toEqual({ tone: 'stopped', label: 'Asleep' })
    expect(computerStatus({ status: 'stopped' })).toEqual({ tone: 'stopped', label: 'Asleep' })
    expect(computerStatus({ status: 'error' })).toEqual({ tone: 'failed', label: 'Failed' })
  })

  it('reads a running computer that is not ready yet as starting once probed', () => {
    expect(computerStatus({ status: 'running', ready: false }, true).label).toBe('Starting')
    expect(computerStatus({ status: 'running' }, true).label).toBe('Starting')
    expect(computerStatus({ status: 'running', ready: false }).label).toBe('Running')
  })
})

describe('a computer whose host cannot be reached', () => {
  it('reads as unavailable, not starting', () => {
    expect(computerStatus({ status: 'running', ready: null }, true)).toEqual({
      tone: 'unavailable',
      label: 'Unavailable',
    })
  })
})

describe('capacityLine', () => {
  it('says new starts wait when every slot is taken', () => {
    expect(capacityLine({ running: 5, max: 5 })).toBe(
      '5 of 5 running · new starts wait for an idle one',
    )
  })

  it('is plain while a slot is free', () => {
    expect(capacityLine({ running: 2, max: 5 })).toBe('2 of 5 running')
  })
})

describe('screenSrc', () => {
  it('embeds the view and points its socket through the relay', () => {
    const src = screenSrc(
      {
        id: 'c1',
        view_path: '/computers/c1/view/vnc.html?autoconnect=1&resize=scale',
      },
      false,
    )
    expect(src).toContain('embedded=1')
    expect(src).toContain('view_only=1')
    expect(src).toContain('autoconnect=1')
    expect(src).toContain('path=computers%2Fc1%2Fview%2Fwebsockify')
  })
})

describe('screenSrc with the path already present', () => {
  it('keeps one path parameter and adds embedded', () => {
    const src = screenSrc(
      {
        id: 'c1',
        view_path:
          '/computers/c1/view/vnc.html?autoconnect=1&resize=scale&path=computers/c1/view/websockify',
      },
      true,
    )
    const params = new URL(src, 'http://x.invalid').searchParams
    expect(params.getAll('path')).toEqual(['computers/c1/view/websockify'])
    expect(params.get('embedded')).toBe('1')
    expect(params.has('view_only')).toBe(false)
  })
})

describe('paths', () => {
  it('walks up to the root and stops', () => {
    expect(parentPath('/home/agent/src/app')).toBe('/home/agent/src')
    expect(parentPath('/home/agent/src')).toBe('/home/agent')
    expect(parentPath('/home/agent')).toBeNull()
    expect(parentPath('/work')).toBeNull()
  })

  it('builds one crumb per directory under the root', () => {
    expect(crumbs('/home/agent/src').map((c) => c.path)).toEqual(['/home/agent', '/home/agent/src'])
    expect(crumbs('/work/a')[0]?.label).toBe('Work')
  })
})

describe('computerOfAgent', () => {
  const computer = (id: string, is_default: boolean, agentIds: string[]) =>
    ({ id, is_default, agents: agentIds.map((agent) => ({ id: agent, name: agent })) }) as Computer

  it('finds the computer an agent is assigned to', () => {
    const list = [computer('a', true, []), computer('b', false, ['x'])]
    expect(computerOfAgent(list, 'x')?.id).toBe('b')
  })

  it('falls back to the default computer for an agent nobody assigned', () => {
    const list = [computer('a', true, []), computer('b', false, ['x'])]
    expect(computerOfAgent(list, 'y')?.id).toBe('a')
  })

  it('has no answer before the list loads', () => {
    expect(computerOfAgent(undefined, 'x')).toBeUndefined()
  })
})

describe('handControl', () => {
  const computer = (fields: Partial<Computer>) =>
    ({ browser: true, is_default: true, status: 'running', held: false, ...fields }) as Computer

  it('offers Take control on the default computer and says why it is blocked while asleep', () => {
    expect(handControl(computer({}))).toEqual({ shown: true, hold: false })
    expect(handControl(computer({ status: 'hibernated' })).disabledReason).toMatch(/asleep/)
  })

  it('offers it on any computer with a browser', () => {
    expect(handControl(computer({ is_default: false })).shown).toBe(true)
    expect(handControl(computer({ browser: false })).shown).toBe(false)
    expect(handControl(computer({ is_default: false, held: true })).hold).toBe(true)
  })

  it('reads an image without the browser from browser_ready alone', () => {
    expect(hasNoBrowser({ browser_ready: false })).toBe(true)
    expect(hasNoBrowser({ browser_ready: null })).toBe(false)
    expect(hasNoBrowser({})).toBe(false)
  })
})

describe('screenLine while holding an agent’s screen', () => {
  it('names the agent whose screen the owner controls', () => {
    const computer = {
      status: 'running',
      held: true,
      held_screen: { agent_name: 'Writer' },
    } as unknown as Computer
    expect(screenLine(computer)).toContain('You have control of Writer’s screen')
    expect(screenLine({ ...computer, held_screen: null })).toContain('You have control.')
  })
})
