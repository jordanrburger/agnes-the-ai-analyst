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

it('lets the other-version note close, and leaves it out once closed', () => {
  const input = versionInput()
  bannerItems(input)[0]?.onDismiss?.()
  expect(input.onDismissVersion).toHaveBeenCalledOnce()
  expect(bannerItems(versionInput(true))).toEqual([])
})

it('says which version is shown and offers the latest when reading an older one', () => {
  const input = versionInput()
  const note = bannerItems(input)[0]
  expect(note).toMatchObject({ title: 'You’re reading v30', detail: 'The latest is v32.' })
  expect(note?.action?.label).toBe('Open latest')
  note?.action?.onClick?.()
  expect(input.onBackToCurrent).toHaveBeenCalledOnce()
  note?.secondary?.onClick?.()
  expect(input.onCompareOlder).toHaveBeenCalledWith(30)
})

it('names the version readers see when reading one newer than it', () => {
  const note = bannerItems({ ...versionInput(), showing: 34 })[0]
  expect(note).toMatchObject({
    title: 'You’re reading v34',
    detail: 'Readers see v32 at the artifact’s link.',
  })
  expect(note?.action?.label).toBe('Open v32')
})

it('shows no version note on the latest version', () => {
  expect(bannerItems({ ...versionInput(), showing: 32 })).toEqual([])
})

it('names the version readers see, not “latest”, when an older version is pinned as current', () => {
  const note = bannerItems({ ...versionInput(), newest: 35 })[0]
  expect(note).toMatchObject({
    title: 'You’re reading v30',
    detail: 'Readers see v32 at the artifact’s link.',
  })
  expect(note?.action?.label).toBe('Open v32')
})
