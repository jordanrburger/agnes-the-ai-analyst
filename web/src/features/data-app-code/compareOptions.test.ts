import { describe, expect, it } from 'vitest'
import type { DataAppDeployment } from '../data-app-detail/api'
import { compareOptions } from './compareOptions'

function deployment(id: string, sha: string, at: string): DataAppDeployment {
  return {
    id,
    sha,
    mode: 'prod',
    state: 'succeeded',
    started_at: at,
    finished_at: at,
  } as DataAppDeployment
}

const deployments = [
  deployment('d2', 'bbbbbbb1234', '2026-11-18T10:00:00Z'),
  deployment('d1', 'aaaaaaa1234', '2026-11-10T10:00:00Z'),
]
const drafts = [
  { slug: 'demo--me', who: 'me', mine: true },
  { slug: 'demo--ann', who: 'ann', mine: false },
]

describe('compareOptions', () => {
  it('lists the start, other drafts and earlier deployments for my draft', () => {
    const options = compareOptions(
      { kind: 'mine' },
      { drafts, deployments, behind: false, mainAhead: false, onDraft: true },
    )
    expect(options.map((option) => option.ref)).toEqual(['', 'live', 'demo--ann', 'deployment:d1'])
    expect(options[0]?.label).toBe('Where the draft started')
    expect(options[2]?.label).toBe("ann's draft")
    expect(options[3]?.label).toMatch(/^Deployed .+ \(aaaaaaa\)$/)
  })

  it('leaves live out while the app has not been deployed', () => {
    const options = compareOptions(
      { kind: 'mine' },
      {
        drafts,
        deployments: [],
        behind: false,
        mainAhead: false,
        onDraft: true,
        liveDeployed: false,
      },
    )
    expect(options.map((option) => option.ref)).toEqual(['', 'demo--ann'])
  })

  it('defaults live to the previous deployment', () => {
    const options = compareOptions(
      { kind: 'live' },
      { drafts, deployments, behind: false, mainAhead: true, onDraft: true },
    )
    expect(options[0]?.ref).toBe('deployment:d1')
    expect(options.map((option) => option.key)).toContain('main')
  })
})
