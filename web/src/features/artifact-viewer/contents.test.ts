import { describe, expect, it } from 'vitest'
import { treeFromMap } from './contents'

const node = (over: Record<string, unknown>) => ({
  id: 'x',
  parent_id: null,
  artifact_id: 'x',
  share_id: 'x',
  page_id: null,
  kind: 'artifact',
  title: 'X',
  url: '/p/x',
  role: 'Reader',
  locked: false,
  access_reason: null,
  access_url: null,
  action_label: null,
  request_access_url: null,
  settings_url: null,
  current: false,
  ancestor: false,
  cycle: false,
  group_label: null,
  position: 0,
  has_more: false,
  explore_url: null,
  path: ['x'],
  ...over,
})

const map = {
  nodes: [
    node({
      id: 'root',
      artifact_id: 'root',
      share_id: 'root',
      kind: 'space',
      title: 'Handbook',
      ancestor: true,
      path: ['root'],
    }),
    node({
      id: 'root/a',
      parent_id: 'root',
      artifact_id: 'a',
      share_id: 'a',
      title: 'Travel',
      current: true,
      group_label: 'Policies',
      position: 1,
      path: ['root', 'a'],
    }),
    node({
      id: 'root/a/pages/p1',
      parent_id: 'root/a',
      artifact_id: 'a',
      share_id: 'a',
      page_id: 'p1',
      kind: 'page',
      title: 'Per diem',
      path: ['root', 'a'],
    }),
    node({
      id: 'root/s',
      parent_id: 'root',
      artifact_id: 's',
      share_id: 's',
      title: 'Salaries',
      locked: true,
      role: null,
      access_reason: 'no_access',
      position: 2,
      path: ['root', 's'],
    }),
  ],
} as never

describe('treeFromMap', () => {
  it('links members inside the space they were reached through', () => {
    const [root] = treeFromMap(map)
    expect(root?.label).toBe('Handbook')
    const travel = root?.children?.find((c) => c.label === 'Travel')
    expect(travel?.current).toBe(true)
    expect(travel?.group).toBe('Policies')
    expect(travel?.meta).toBe('You are a Reader')
  })

  it('opens a Page from its artifact, first under it and outside any group', () => {
    const page = treeFromMap(map)[0]?.children?.find((c) => c.label === 'Travel')?.children?.[0]
    expect(page?.label).toBe('Per diem')
    expect(page?.group).toBeUndefined()
    expect(page?.href).toBe('/artifacts/a?space=root&space_path=root&page=p1')
  })

  it('offers access to a locked member without a link to it', () => {
    const locked = treeFromMap(map)[0]?.children?.find((c) => c.label === 'Salaries')
    expect(locked?.href).toBeUndefined()
    expect(locked?.locked?.action).toEqual({
      label: 'Request access',
      href: '/artifacts-access?share=s',
    })
  })

  it('lets the editor decorate its own document and Pages and leaves others alone', () => {
    const picked: (string | null)[] = []
    const tree = treeFromMap(map, null, (n, item) =>
      n.artifact_id === 'a'
        ? { ...item, changed: n.page_id === 'p1', onSelect: () => picked.push(n.page_id ?? null) }
        : item,
    )
    const doc = tree[0]?.children?.find((c) => c.label === 'Travel')
    const page = doc?.children?.[0]
    const other = tree[0]?.children?.find((c) => c.label === 'Salaries')
    page?.onSelect?.()
    doc?.onSelect?.()
    expect(picked).toEqual(['p1', null])
    expect(page?.changed).toBe(true)
    expect(doc?.changed).toBe(false)
    expect(other?.onSelect).toBeUndefined()
  })
})
