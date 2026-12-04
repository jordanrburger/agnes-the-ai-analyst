import { describe, expect, it } from 'vitest'
import type { ActivitySummary } from './api'
import {
  ACTIVE_DAY_METHOD,
  UPLOAD_ONLY_TITLE,
  activityNoteItems,
  overviewMeta,
  recordHref,
} from './sections'

describe('overviewMeta', () => {
  it('explains how days are counted in both the settled and the updating state', () => {
    const range = '4 Oct – 2 Nov 2026'
    for (const meta of [overviewMeta(range, null), overviewMeta(range, 90)]) {
      expect(meta).toContain(range)
      expect(meta.endsWith(ACTIVE_DAY_METHOD)).toBe(true)
    }
  })
})

function summary(upload_only: boolean | null, sessions: number): ActivitySummary {
  return {
    days: 30,
    period_days_choices: [7, 30, 90],
    upload_only,
    strip: { sessions, pending_sessions: 0 },
  } as unknown as ActivitySummary
}

describe('activityNoteItems', () => {
  it('warns a viewer without session telemetry before any other note', () => {
    expect(activityNoteItems(summary(true, 3)).map((item) => item.title)).toEqual([
      UPLOAD_ONLY_TITLE,
    ])
    const both = activityNoteItems(summary(true, 0))
    expect(both.map((item) => item.tone)).toEqual(['warn', 'neutral'])
    expect(both[0]?.title).toBe(UPLOAD_ONLY_TITLE)
  })

  it('says nothing about telemetry when the viewer has a token or the switch is off', () => {
    expect(activityNoteItems(summary(false, 3))).toEqual([])
    expect(activityNoteItems(summary(null, 3))).toEqual([])
    expect(activityNoteItems(summary(null, 0)).map((item) => item.id)).toEqual(['empty'])
  })
})

describe('recordHref', () => {
  it('keeps a chosen rhythm metric in record links', () => {
    expect(recordHref(30, 'sessions', 'prompts')).toBe(
      '/me/activity?days=30&view=sessions&rhythm=prompts',
    )
    expect(recordHref(30, 'sessions')).toBe('/me/activity?days=30&view=sessions')
  })
})
