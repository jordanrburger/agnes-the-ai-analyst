import { describe, expect, it } from 'vitest'
import { applyFacets, facetDisplay, facetOptions } from '../../patterns/facets'
import { loadSpaces, memberPairs, spaceUnavailable } from './AddToSpaceDialog'
import { PAGE, SPACE, APP, kindOf } from './appRows'
import { spaceLabel } from './ArtifactsFiltersPage'
import { spaceFacts } from './columns'
import { rowFacets } from './rowFacets'
import { listQuery, spaceFacetQuery, validateSearch } from './state'
import type { ArtifactRowData } from './types'

const row = (over: Partial<ArtifactRowData> = {}) =>
  ({ id: 'a', title: 'A', ...over }) as ArtifactRowData

describe('spaces in the Artifacts list', () => {
  it('names three kinds: artifact, space and app', () => {
    expect(kindOf(row())).toBe(PAGE)
    expect(PAGE).toBe('Artifact')
    expect(kindOf(row({ is_space: true }))).toBe(SPACE)
    expect(kindOf(row({ app: {} as never }))).toBe(APP)
  })

  it('keeps old Page links working as Artifact', () => {
    expect(validateSearch({ kind: 'Page' }).kind).toBe('Artifact')
    expect(validateSearch({ kind: 'Page,Artifact' }).kind).toBe('Artifact')
  })

  it('says how big a space is and which spaces a document sits in', () => {
    expect(spaceFacts(row({ is_space: true, space_member_count: 1 }))).toBe('1 document')
    expect(spaceFacts(row({ is_space: true, space_member_count: 12 }))).toBe('12 documents')
    expect(spaceFacts(row({ is_space: true, space_member_count: 0 }))).toBe('No documents yet')
    expect(spaceFacts(row({ spaces: [{ id: 's', title: 'Finance handbook' }] }))).toBe(
      'In Finance handbook',
    )
    expect(
      spaceFacts(
        row({
          spaces: [
            { id: 's1', title: 'One' },
            { id: 's2', title: 'Two' },
            { id: 's3', title: 'Three' },
          ],
        }),
      ),
    ).toBe('In One and 2 more spaces')
    expect(spaceFacts(row())).toBeNull()
  })

  it('filters by the spaces a document sits in', () => {
    const facet = rowFacets(null, 'all').find((f) => f.key === 'space')!
    expect(facet.label).toBe('In space')
    expect(facet.values(row({ spaces: [{ id: 's', title: 'Policies' }] }))).toEqual(['s'])
    expect(facet.display?.('s')).toBe('Policies')
  })

  it('asks the server for one space, like Origin', () => {
    const query = listQuery({ space: 'S1', origin: 'confluence' })
    expect(query.space).toBe('S1')
    const counts = spaceFacetQuery(query)
    expect(counts.space).toBeUndefined()
    expect(counts.origin).toBe('confluence')
    expect('limit' in counts).toBe(false)
  })

  it('asks the server for spaces only when Kind is just Space', () => {
    expect(listQuery({ kind: 'Space' }).is_space).toBe(true)
    expect(listQuery({ kind: 'Space,Artifact' }).is_space).toBeUndefined()
    expect(listQuery({}).is_space).toBeUndefined()
  })

  it('never shows a raw id for a space the reader cannot open', () => {
    const counted = [{ space: 'S1', title: 'Finance handbook', count: 4 }]
    expect(spaceLabel('S1', counted)).toBe('Finance handbook')
    expect(spaceLabel('S9', counted, (id) => id)).toBe('A space you can’t open')
    expect(spaceLabel('S9', undefined, (id) => id)).toBe('S9')
  })

  it('keeps naming a chosen space when the results come back empty', () => {
    const first = rowFacets(null, 'all').find((f) => f.key === 'space')!
    first.values(row({ spaces: [{ id: 'kept', title: 'Handbook' }] }))
    const next = rowFacets(null, 'all').find((f) => f.key === 'space')!
    expect(next.display?.('kept')).toBe('Handbook')
  })

  it('keeps same-named spaces apart in the filter', () => {
    const facet = rowFacets(null, 'all').find((f) => f.key === 'space')!
    const rows = [
      row({ id: 'a', spaces: [{ id: 's1', title: 'Policies' }] }),
      row({ id: 'b', spaces: [{ id: 's2', title: 'Policies' }] }),
    ]
    const options = facetOptions(rows, facet)
    expect(options).toEqual(['s1', 's2'])
    expect(applyFacets(rows, [facet], { space: ['s1'] }).map((r) => r.id)).toEqual(['a'])
    const shown = facetDisplay(facet, options)
    expect(shown('s1')).not.toBe(shown('s2'))
  })

  it('lets a selected space take the other selected artifacts', () => {
    const editable = { id: 's', capabilities: { edit: true } }
    const space = row({ id: 's' })
    expect(spaceUnavailable(editable, 's', [space])).toBe('A space can’t hold itself.')
    expect(spaceUnavailable(editable, 's', [space, row({ id: 'b' })])).toBeNull()
    expect(
      spaceUnavailable(editable, 's', [space, row({ id: 'b', spaces: [{ id: 's', title: 'S' }] })]),
    ).toBe('Already in this space.')
    expect(memberPairs(['s', 't'], [space, row({ id: 'b' })])).toEqual([
      { space: 's', member: 'b' },
      { space: 't', member: 's' },
      { space: 't', member: 'b' },
    ])
  })

  it('pages through every space for the picker', async () => {
    const offsets: number[] = []
    const api = {
      GET: async (_path: string, init: { params: { query: { offset: number } } }) => {
        const offset = init.params.query.offset
        offsets.push(offset)
        const size = offset === 0 ? 200 : 1
        return {
          data: {
            data: Array.from({ length: size }, (_, i) => ({ id: `s${offset + i}` })),
            total: 201,
          },
          error: undefined,
          response: { ok: true },
        }
      },
    }
    const spaces = await loadSpaces(api as never)
    expect(spaces).toHaveLength(201)
    expect(offsets).toEqual([0, 200])
  })
})
