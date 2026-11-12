import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import type { ImprovementApi } from './api'
import type { ReviewRoles } from './paths'
import { reviewQueueSummary } from './proposalList'
import type { ProposalListParams, ProposalPage } from './types'

const ADMIN: ReviewRoles = {
  isAdmin: true,
  curator: true,
  metricOwner: false,
  curatorTools: false,
  curatedDomainIds: [],
  questions: true,
  skillProposals: false,
}

describe('Inbox review queue summary', () => {
  it('asks only for the kinds the viewer reviews, so a switched-off kind cannot fail it', async () => {
    const asked: string[] = []
    const client = {
      proposalPage: async (params: ProposalListParams = {}): Promise<ProposalPage> => {
        const kind = params.target_kind ?? 'memory'
        asked.push(kind)
        if (kind === 'skill') throw new ApiError('skill_proposals_disabled', 404)
        return {
          proposals: [],
          status_counts: kind === 'memory' ? { drafted: 13 } : {},
          next_cursor: null,
        } as unknown as ProposalPage
      },
    } as unknown as ImprovementApi

    const summary = await reviewQueueSummary(client, ADMIN, 5)

    expect(summary.total).toBe(13)
    expect(asked).toContain('memory')
    expect(asked).not.toContain('skill')
  })
})
