import { describe, expect, it } from 'vitest'
import { appStatusLabel } from './present'
import type { DataAppDetail } from './types'

const app = (state: string, kind: DataAppDetail['kind'] = 'hosted') =>
  ({ state, state_label: '', kind }) as DataAppDetail

describe('app status readout', () => {
  it('names the state the apps list shows', () => {
    expect(appStatusLabel(app('running'))).toBe('Ready')
    expect(appStatusLabel(app('sleeping'))).toBe('Sleeping')
    expect(appStatusLabel(app('stopped'))).toBe('Stopped')
    expect(appStatusLabel(app('running', 'linked'))).toBe('Linked')
  })
})
