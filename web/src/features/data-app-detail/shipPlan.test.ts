import { describe, expect, it } from 'vitest'
import { firstLine, shipPlan } from './shipPlan'

const commit = (sha: string, message: string) => ({ sha, message, author_name: 'Roman Novák' })

describe('shipPlan', () => {
  it('names the live commit when a redeploy ships nothing new', () => {
    const plan = shipPlan({
      name: 'CFO Daily OS',
      liveSha: 'e42166e3b04c',
      headSha: 'e42166e3b04c',
      newCommits: [],
    })
    expect(plan.title).toBe('Redeploy CFO Daily OS?')
    expect(plan.body).toContain('ships e42166e again')
    expect(plan.sha).toBe('e42166e3b04c')
  })

  it('names the new commits and pins the deploy to the head it showed', () => {
    const plan = shipPlan({
      name: 'CFO Daily OS',
      liveSha: 'e42166e3b04c',
      headSha: 'a1b2c3d4e5f6',
      newCommits: [commit('a1b2c3d4e5f6', 'Fix accrual\nmore'), commit('99887766', 'Add KPI')],
    })
    expect(plan.confirmLabel).toBe('Deploy a1b2c3d')
    expect(plan.body).toContain('2 new commits since the live version e42166e')
    expect(plan.sha).toBe('a1b2c3d4e5f6')
    expect(plan.commits).toHaveLength(2)
  })

  it('still asks when it could not see the code', () => {
    const plan = shipPlan({ name: 'X', liveSha: 'abc', headSha: undefined, newCommits: [] })
    expect(plan.sha).toBeNull()
    expect(plan.confirmLabel).toBe('Deploy')
  })

  it('shows only the first line of a commit message', () => {
    expect(firstLine('Fix accrual\n\nlong body')).toBe('Fix accrual')
  })
})
