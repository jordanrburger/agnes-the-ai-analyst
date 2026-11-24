import { expect, it, vi } from 'vitest'
import { bannerItems, type BannerInput } from './banners'

const input = (data_outcome: unknown) =>
  ({
    trashed: false,
    showing: null,
    head: 1,
    changes: null,
    requests: [{ id: 'r1', requester: { name: 'Ann' }, data_outcome }],
    onDecide: vi.fn(),
  }) as unknown as BannerInput

it('offers Approve only when approving would be accepted, and says why not', () => {
  const refused = bannerItems(input({ data: 'needs_data_approval', approvable: false }))[0]
  expect(refused?.action).toBeUndefined()
  expect(refused?.detail).toMatch(/Needs data approval/)
  expect(refused?.onDismiss).toBeDefined()
  const blocked = bannerItems(
    input({
      data: 'blocked',
      approvable: true,
      blockers: [{ kind: 'group', id: 'g', name: 'Operations' }],
    }),
  )[0]
  expect(blocked?.action).toMatchObject({ label: 'Approve' })
  expect(blocked?.detail).toMatch(/without the data/)
})
