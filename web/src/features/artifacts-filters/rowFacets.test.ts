import { describe, expect, it } from 'vitest'
import type { DataAppRow } from '../data-apps-index/types'
import type { ArtifactRowData } from './types'
import { appToRow } from './appRows'
import { rowFacets } from './rowFacets'

const app = (state: string, kind = 'hosted') =>
  appToRow({ slug: state, name: state, kind, state, owner_name: 'Dana Novak' } as DataAppRow)

describe('status facet for apps', () => {
  const status = rowFacets(null, 'all').find((f) => f.key === 'state')!

  it('lets running and sleeping apps be picked too', () => {
    expect(status.values(app('running'))).toEqual(['Running'])
    expect(status.values(app('sleeping'))).toEqual(['Sleeping'])
    expect(status.values(app('deploying'))).toEqual(['Publishing'])
    expect(status.values(app('linked', 'linked'))).toEqual([])
    expect(status.values(app('error'))).toEqual(['Failed'])
    expect(status.values(app('stopped'))).toEqual(['Stopped'])
    expect(status.values(app('created'))).toEqual(['Not published yet'])
  })
})

describe('status facet while Draft/Final is off', () => {
  const page = (status: string | null) =>
    ({ id: 'p1', title: 'Page', status }) as unknown as ArtifactRowData

  it('offers no Draft or Final and files no artifact under them', () => {
    const status = rowFacets(null, 'all', undefined, new Date(), false, false).find(
      (f) => f.key === 'state',
    )!
    expect(status.options).toEqual([])
    expect(status.values(page('final'))).toEqual([])
    expect(status.values(page(null))).toEqual([])
    expect(status.values(app('running'))).toEqual(['Running'])
  })

  it('keeps Draft and Final while it is on', () => {
    const status = rowFacets(null, 'all').find((f) => f.key === 'state')!
    expect(status.options).toEqual(['Draft', 'Final'])
    expect(status.values(page('final'))).toEqual(['Final'])
    expect(status.values(page(null))).toEqual([])
  })
})

describe('hosting facet', () => {
  const hosting = rowFacets(null, 'all').find((f) => f.key === 'hosting')!

  it('tells hosted apps from linked ones and leaves pages out', () => {
    expect(hosting.values(app('running'))).toEqual(['Hosted'])
    expect(hosting.values(app('linked', 'linked'))).toEqual(['Linked'])
    expect(hosting.values({ id: 'p1', title: 'Page', content_kind: 'document' })).toEqual([])
  })
})
