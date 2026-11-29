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

const versionInput = (versionShut = false): BannerInput => ({
  trashed: false,
  showing: 30,
  head: 32,
  versionShut,
  onDismissVersion: vi.fn(),
  onBackToCurrent: vi.fn(),
  onCompareOlder: vi.fn(),
  changes: null,
  highlight: false,
  onHighlight: vi.fn(),
  onDismissChanges: vi.fn(),
  onCompare: vi.fn(),
  requests: [],
  onDecide: vi.fn(),
})

it('lets the other-version note close, and keeps it closed for that version', () => {
  const input = versionInput()
  bannerItems(input)[0]?.onDismiss?.()
  expect(input.onDismissVersion).toHaveBeenCalledOnce()
  expect(bannerItems(versionInput(true))).toEqual([])
})
