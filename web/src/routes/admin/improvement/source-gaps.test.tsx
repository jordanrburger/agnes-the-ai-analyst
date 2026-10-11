import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, proposal, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/source-gaps', () => {
  it('lists an open source gap, linking to its proposal', async () => {
    renderAt('/admin/improvement/source-gaps', {
      'GET /api/memory/proposals': () =>
        json({
          proposals: [
            proposal({
              target_kind: 'semantic_model',
              semantic: {
                model_id: 'sm_1',
                address: 'orders.status',
                op: 'replace_text',
                base_text: '',
                current_text: '',
                new_text: 'N/A means unknown',
                probe_verdict: 'confirmed',
                probe_reason: null,
                supersedes_memory_item_ids: [],
              },
            }),
          ],
        }),
      'GET /api/admin/semantic-annotations': () => json({ annotations: [] }),
    })
    expect(await screen.findByRole('link', { name: 'orders.status' })).toHaveAttribute(
      'href',
      '/admin/improvement/proposals/prop_1',
    )
  })
})
