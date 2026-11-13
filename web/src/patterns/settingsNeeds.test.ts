import { describe, expect, it } from 'vitest'
import { needWarning, unmetNeed, type SettingItem, type SettingsChange } from './settingsParts'

const items = new Map<string, Pick<SettingItem, 'needs'>>([
  ['features.directory', {}],
  ['features.people', { needs: [{ key: 'features.directory', label: 'Directory' }] }],
  ['features.capabilities', { needs: [{ key: 'features.people', label: 'People section' }] }],
])

const on =
  (...keys: string[]) =>
  (key: string) =>
    keys.includes(key)

describe('unmetNeed', () => {
  it('names the switch that is off', () => {
    const view = on('features.directory')
    expect(unmetNeed(items.get('features.capabilities')!, view, items)).toBe('People section')
  })

  it('follows the chain down to the first switch that is off', () => {
    expect(unmetNeed(items.get('features.capabilities')!, on('features.people'), items)).toBe(
      'Directory',
    )
  })

  it('is quiet when everything is on', () => {
    const view = on('features.directory', 'features.people')
    expect(unmetNeed(items.get('features.capabilities')!, view, items)).toBeNull()
  })
})

describe('needWarning', () => {
  const change = (after: boolean): SettingsChange =>
    ({ item: { label: 'Capabilities' }, before: !after, after, reset: false }) as SettingsChange

  it('warns when switching on', () => {
    expect(needWarning(change(true), 'People section')).toBe(
      'Capabilities is switched on but needs People section, which is switched off.',
    )
  })

  it('does not warn when switching off', () => {
    expect(needWarning(change(false), 'People section')).toBeUndefined()
  })
})
