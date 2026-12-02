import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { ConnectionSource } from '../my-connections/api'
import { ALL_FEATURES, homeDashboardApi } from './api'
import type { DayGroup } from './dayModel'
import { dayGroups, startSteps } from './HomePage'
import {
  DEFAULT_LAYOUT,
  availableSections,
  layoutPresets,
  presetOf,
  toggled,
  withPreset,
} from './homeLayout'

const OFF = { artifacts: false, agents: true }

const group = (kind: 'meeting' | 'task', state: DayGroup['state']): DayGroup => ({
  kind,
  state,
  items: [],
  source: { id: kind, name: kind === 'meeting' ? 'Google Calendar' : 'Linear' },
})

describe('Home with Artifacts switched off', () => {
  it('drops the artifact sections and the layout that leads with numbers', () => {
    expect(availableSections(OFF).map((s) => s.key)).toEqual(['needs', 'today', 'tasks', 'new'])
    const presets = layoutPresets(OFF)
    expect(presets.map((p) => p.key)).toEqual(['day', 'inbox'])
    expect(presets.every((p) => !/number/i.test(p.description))).toBe(true)
  })

  it('still recognises a layout while its artifact sections are gone', () => {
    expect(presetOf(withPreset(DEFAULT_LAYOUT, 'inbox'), OFF)).toBe('inbox')
    const day = toggled(withPreset(DEFAULT_LAYOUT, 'day'), 'section:numbers', false)
    expect(presetOf(day, OFF)).toBe('day')
    expect(presetOf(day)).toBeUndefined()
  })

  it('never asks the server for pins, candidates or artifacts', async () => {
    const GET = vi.fn()
    const client = homeDashboardApi({ GET } as unknown as ApiClient, OFF)
    await expect(client.pins()).resolves.toEqual({ pins: [], limit: 0 })
    await expect(client.candidates()).resolves.toEqual({
      candidates: [],
      usage: [],
      metrics: [],
      apps: [],
    })
    await expect(client.recentArtifacts()).resolves.toEqual([])
    expect(GET).not.toHaveBeenCalled()
  })

  it('reads a feature-off answer as nothing to show and keeps real failures', async () => {
    const answer = (status: number, code: string) =>
      ({
        GET: () =>
          Promise.resolve({
            error: { detail: { error: code } },
            response: new Response(null, { status }),
          }),
      }) as unknown as ApiClient
    await expect(
      homeDashboardApi(answer(404, 'artifacts_disabled'), ALL_FEATURES).pins(),
    ).resolves.toEqual({
      pins: [],
      limit: 0,
    })
    await expect(
      homeDashboardApi(answer(500, 'internal'), ALL_FEATURES).pins(),
    ).rejects.toBeInstanceOf(ApiError)
  })
})

describe('Start here steps', () => {
  it('offers only what this person can do, four at most', () => {
    expect(
      startSteps({
        features: ALL_FEATURES,
        canAsk: true,
        meeting: group('meeting', 'not-connected'),
        tasks: group('task', 'expired'),
      }),
    ).toEqual(['ask', 'calendar', 'agent', 'pin'])
    expect(startSteps({ features: ALL_FEATURES, canAsk: true, pinned: true })).toEqual([
      'ask',
      'agent',
    ])
    expect(
      startSteps({ features: OFF, canAsk: true, tasks: group('task', 'not-connected') }),
    ).toEqual(['ask', 'agent', 'linear'])
    expect(
      startSteps({
        features: { artifacts: false, agents: false },
        canAsk: false,
        meeting: group('meeting', 'ready'),
        tasks: group('task', 'not-offered'),
      }),
    ).toEqual([])
  })
})

describe('Today without a calendar on offer', () => {
  const summary = { agents: [], schedules: [], connections: [] as ConnectionSource[] }

  it('leaves the calendar out unless the person asked for it', () => {
    expect(dayGroups(summary, DEFAULT_LAYOUT)).toEqual([])
    expect(dayGroups(summary, toggled(DEFAULT_LAYOUT, 'meeting', true))[0]?.state).toBe(
      'not-offered',
    )
  })
})
