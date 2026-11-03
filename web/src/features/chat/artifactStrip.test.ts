import { describe, expect, it } from 'vitest'
import { rowActivity } from './artifactStrip'
import type { ConversationArtifact } from './model'

const artifact = (patch: Partial<ConversationArtifact>): ConversationArtifact =>
  ({
    artifact_id: 'a1',
    share_id: 's1',
    title: 'Revenue',
    url: 'https://reader.example.com/p/s1',
    version: 3,
    roles: ['read'],
    new_version: null,
    comment_url: null,
    ...patch,
  }) as ConversationArtifact

describe('rowActivity', () => {
  it('shows the version read', () => {
    expect(rowActivity(artifact({}))).toBe('Read v3')
  })

  it('names only the weightiest thing that happened', () => {
    expect(rowActivity(artifact({ roles: ['read', 'new version'], new_version: 4 }))).toBe(
      'Published v4',
    )
    expect(rowActivity(artifact({ roles: ['read', 'commented', 'discussed'] }))).toBe(
      'Commented on v3',
    )
    expect(rowActivity(artifact({ roles: ['read', 'discussed'] }))).toBe('Discussed v3')
  })

  it('drops a version that is not a whole number', () => {
    expect(rowActivity(artifact({ version: null, roles: ['new version'] }))).toBe('Published')
    expect(rowActivity(artifact({ version: null }))).toBe('Read')
  })
})
