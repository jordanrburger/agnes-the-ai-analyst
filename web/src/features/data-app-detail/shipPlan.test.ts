import { describe, expect, it } from 'vitest'
import { shipPlan } from './shipPlan'

const commit = (sha: string) => ({ sha, message: 'Change', author_name: 'Roman Novák' })

describe('shipPlan', () => {
  it('pins a redeploy to the live commit when main has nothing new', () => {
    const plan = shipPlan({ name: 'X', liveSha: 'e42166e3', headSha: 'e42166e3', newCommits: [] })
    expect(plan.sha).toBe('e42166e3')
    expect(plan.commits).toHaveLength(0)
  })

  it('pins the deploy to the main commit it showed, not the live one', () => {
    const plan = shipPlan({
      name: 'X',
      liveSha: 'e42166e3',
      headSha: 'a1b2c3d4',
      newCommits: [commit('a1b2c3d4'), commit('99887766')],
    })
    expect(plan.sha).toBe('a1b2c3d4')
    expect(plan.commits).toHaveLength(2)
  })

  it('pins main even when no commit list came back for it', () => {
    const plan = shipPlan({ name: 'X', liveSha: 'e42166e3', headSha: 'a1b2c3d4', newCommits: [] })
    expect(plan.sha).toBe('a1b2c3d4')
  })

  it('pins nothing when it could not see the code', () => {
    const plan = shipPlan({
      name: 'X',
      liveSha: null,
      headSha: undefined,
      newCommits: [],
      branch: 'main',
    })
    expect(plan.sha).toBeNull()
  })

  it('keeps the pin it showed when a later check fails', () => {
    const plan = shipPlan({
      name: 'X',
      liveSha: 'e42166e3',
      headSha: 'a1b2c3d4',
      newCommits: [commit('a1b2c3d4')],
      unchecked: true,
    })
    expect(plan.sha).toBe('a1b2c3d4')
    expect(plan.kind).toBe('deploy')
  })
})
