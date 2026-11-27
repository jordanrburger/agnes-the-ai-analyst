import { describe, expect, it } from 'vitest'
import {
  artifactLabel,
  isLinkInput,
  overCapLabel,
  parseArtifactRef,
  pastedRef,
  restoreArtifacts,
  stageArtifact,
  type StagedArtifact,
} from './artifactPick'

const item = (ref: string): StagedArtifact => ({ ref, id: ref, title: '', version: null })

describe('artifact picker', () => {
  it('reads a reference from a pasted link', () => {
    expect(parseArtifactRef('https://x.example/p/abc123/v/2')).toBe('abc123')
    expect(parseArtifactRef('/artifacts/abc123/ask')).toBe('abc123')
    expect(parseArtifactRef('/chat?artifact=abc123')).toBe('abc123')
    expect(pastedRef('revenue')).toBeNull()
    expect(pastedRef('/artifacts/abc123')).toBe('abc123')
    expect(isLinkInput('quarterlyrevenueanalysis')).toBe(false)
    expect(isLinkInput('https://x.example/p/abc123')).toBe(true)
  })

  it('stages up to five, without duplicates', () => {
    let staged: StagedArtifact[] = []
    for (const ref of ['a', 'b', 'c', 'd', 'e']) staged = stageArtifact(staged, item(ref)).staged
    expect(stageArtifact(staged, item('a')).outcome).toBe('duplicate')
    expect(stageArtifact(staged, item('f')).outcome).toBe('full')
    expect(stageArtifact(staged, item('bad ref')).outcome).toBe('invalid')
  })

  it('labels a chip with its title and version and says how far over the cap it is', () => {
    expect(artifactLabel({ ref: 'r', title: 'Q3 report', version: 2 })).toContain('Q3 report')
    expect(artifactLabel({ ref: 'r', title: ' ', version: null })).toContain('r')
    const restored = restoreArtifacts([item('a')], ['b', 'c', 'd', 'e', 'f'].map(item))
    expect(restored).toHaveLength(6)
    expect(overCapLabel(6)).toContain('6')
    expect(overCapLabel(5)).toBe('')
    expect(overCapLabel(2, 3)).toBe('')
    expect(overCapLabel(3, 3)).toBe('6 of 5 with the queued message — remove one to send')
  })
})
