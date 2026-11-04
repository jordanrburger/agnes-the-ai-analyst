import { describe, expect, it } from 'vitest'
import { PAGE, SPACE, APP, kindOf } from './appRows'
import { spaceFacts } from './columns'
import { rowFacets } from './rowFacets'
import { validateSearch } from './state'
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
    expect(facet.values(row({ spaces: [{ id: 's', title: 'Policies' }] }))).toEqual(['Policies'])
  })
})
