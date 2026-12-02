import { describe, expect, it } from 'vitest'
import { appState, appStatusLabel } from './present'
import type { DataAppDetail } from './types'

const app = (state: string, kind: DataAppDetail['kind'] = 'hosted') =>
  ({ state, state_label: '', kind }) as DataAppDetail

describe('app status readout', () => {
  it.each([
    ['running', 'hosted', 'Ready'],
    ['sleeping', 'hosted', 'Sleeping'],
    ['stopped', 'hosted', 'Stopped'],
    ['running', 'linked', 'External'],
  ] as const)('names the %s %s app %s, as the apps list does', (state, kind, label) => {
    expect(appStatusLabel(app(state, kind))).toBe(label)
  })
})

describe('app state while waking', () => {
  it('calls a wake Starting rather than Deploying', () => {
    expect(appState({ state: 'deploying', state_label: '', state_detail: 'waking' }).label).toBe(
      'Starting',
    )
    expect(appState({ state: 'deploying', state_label: '' }).label).toBe('Deploying')
  })
})
