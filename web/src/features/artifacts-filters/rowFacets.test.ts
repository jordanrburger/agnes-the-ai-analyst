import { describe, expect, it } from 'vitest'
import type { DataAppRow } from '../data-apps-index/types'
import { appToRow } from './appRows'
import { listWords } from './format'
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

describe('hosting facet', () => {
  const hosting = rowFacets(null, 'all').find((f) => f.key === 'hosting')!

  it('tells hosted apps from linked ones and leaves pages out', () => {
    expect(hosting.values(app('running'))).toEqual(['Hosted'])
    expect(hosting.values(app('linked', 'linked'))).toEqual(['Linked'])
    expect(hosting.values({ id: 'p1', title: 'Page' })).toEqual([])
  })
})

describe('listWords', () => {
  it('joins filter names the way a sentence does', () => {
    expect(listWords(['Data'])).toBe('Data')
    expect(listWords(['Tags', 'Data'])).toBe('Tags and Data')
    expect(listWords(['Tags', 'Data', 'Topic'])).toBe('Tags, Data and Topic')
  })
})
