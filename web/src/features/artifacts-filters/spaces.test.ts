import { describe, expect, it } from 'vitest'
import { applyFacets, facetDisplay, facetOptions } from '../../patterns/facets'
import { addArtifactsLabel, undoOps } from '../artifact-detail/AddArtifactsDialog'
import { artifactCount } from '../artifact-detail/InSpaces'
import {
  ancestorsOf,
  canEditSomeSpace,
  changeLabel,
  doneMessage,
  loadSpaces,
  membershipOps,
  nextState,
  rowChange,
  spaceOptions,
  withApplied,
} from './AddToSpaceDialog'
import { PAGE, SPACE, APP, kindOf } from './appRows'
import { spaceLabel } from './ArtifactsFiltersPage'
import { spaceFacts } from './columns'
import { rowFacets } from './rowFacets'
import { listQuery, REPORT, spaceFacetQuery, validateSearch } from './state'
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
    expect(spaceFacts(row({ is_space: true, space_member_count: 1 }))).toBe('1 artifact')
    expect(spaceFacts(row({ is_space: true, space_member_count: 12 }))).toBe('12 artifacts')
    expect(spaceFacts(row({ is_space: true, space_member_count: 0 }))).toBe('No artifacts yet')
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
    expect(counts.space).toBe('S1')
    expect(counts.origin).toBe('confluence')
    expect('limit' in counts).toBe(false)
  })

  it('asks the server for spaces only when Kind is just Space', () => {
    expect(listQuery({ kind: 'Space' }).is_space).toBe(true)
    expect(listQuery({ kind: 'Space,Artifact' }).is_space).toBeUndefined()
    expect(listQuery({ kind: `${REPORT}` }).report).toBe(true)
    expect(listQuery({ kind: `Space,${REPORT}` }).report).toBeUndefined()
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

  it('shows the spaces an artifact is in first, ticked, and hides ones you cannot change', () => {
    const team = { id: 't', title: 'Team policies', capabilities: { edit: true } }
    const finance = { id: 'f', title: 'Finance handbook', capabilities: { edit: true } }
    const locked = { id: 'l', title: 'Salary bands', capabilities: { edit: false } }
    const hidden = { id: 'h', title: 'Board', capabilities: { edit: false } }
    const artifact = row({
      id: 'a',
      spaces: [
        { id: 'f', title: 'Finance handbook' },
        { id: 'l', title: 'Salary bands' },
      ],
    })
    const options = spaceOptions([team, finance, locked, hidden], [artifact])
    expect(options.map((option) => [option.name, option.initial, option.editable])).toEqual([
      ['Finance handbook', 'on', true],
      ['Salary bands', 'on', false],
      ['Team policies', 'off', true],
    ])
  })

  it('marks a space that holds only some of the selection, and never offers a space to itself', () => {
    const team = { id: 't', title: 'Team', capabilities: { edit: true } }
    const a = row({ id: 'a', spaces: [{ id: 't', title: 'Team' }] })
    const b = row({ id: 'b' })
    expect(spaceOptions([team], [a, b])[0]?.initial).toBe('some')
    expect(spaceOptions([team], [row({ id: 't' })])).toEqual([])
  })

  it('cycles a mixed space through all, none and back to mixed', () => {
    expect(nextState('some', 'some')).toBe('on')
    expect(nextState('on', 'some')).toBe('off')
    expect(nextState('off', 'some')).toBe('some')
    expect(nextState('off', 'off')).toBe('on')
  })

  it('turns ticks into adds and removes, and names the change on the button', () => {
    const team = { id: 't', title: 'Team policies', capabilities: { edit: true } }
    const finance = { id: 'f', title: 'Finance handbook', capabilities: { edit: true } }
    const a = row({ id: 'a', spaces: [{ id: 'f', title: 'Finance handbook' }] })
    const b = row({ id: 'b' })
    const options = spaceOptions([team, finance], [a, b])
    const nameOf = (id: string) => (id === 't' ? 'Team policies' : 'Finance handbook')
    const add = membershipOps(options, { t: 'on' }, [a, b])
    expect(add).toEqual([
      { space: 't', member: 'a', op: 'add' },
      { space: 't', member: 'b', op: 'add' },
    ])
    expect(changeLabel(add, nameOf)).toBe('Add to Team policies')
    expect(doneMessage(add, nameOf)).toBe('Added to Team policies')
    const both = membershipOps(options, { t: 'on', f: 'off' }, [a, b])
    expect(both).toContainEqual({ space: 'f', member: 'a', op: 'remove' })
    expect(changeLabel(both, nameOf)).toBe('Add to 1 space · remove from 1 space')
    expect(membershipOps(options, {}, [a, b])).toEqual([])
    expect(changeLabel([], nameOf)).toBe('Add to space')
  })

  it('says on each row what saving will do', () => {
    const team = { id: 't', title: 'Team', capabilities: { edit: true } }
    const a = row({ id: 'a', spaces: [{ id: 't', title: 'Team' }] })
    const b = row({ id: 'b' })
    const [mixed] = spaceOptions([team], [a, b])
    expect(rowChange(mixed!, 'some', [a, b])).toEqual({ text: 'In 1 of 2', removing: false })
    expect(rowChange(mixed!, 'on', [a, b])?.text).toBe('1 artifact will be added')
    expect(rowChange(mixed!, 'off', [a, b])).toEqual({
      text: '1 artifact will be removed',
      removing: true,
    })
    const [one] = spaceOptions([team], [a])
    expect(rowChange(one!, 'off', [a])).toEqual({ text: 'Will be removed', removing: true })
    expect(rowChange(one!, 'on', [a])).toBeNull()
  })

  it('names how many artifacts moved when several were selected', () => {
    const ops = [
      { space: 't', member: 'a', op: 'add' as const },
      { space: 't', member: 'b', op: 'add' as const },
    ]
    expect(doneMessage(ops, () => 'Team', 2)).toBe('Added 2 artifacts to Team')
    expect(doneMessage([{ space: 't', member: 'a', op: 'remove' }], () => 'Team')).toBe(
      'Removed from Team',
    )
  })

  it('offers Add to space only to people who can edit a space', () => {
    expect(canEditSomeSpace([{ id: 's', capabilities: { edit: false } }])).toBe(false)
    expect(canEditSomeSpace([{ id: 's', capabilities: { edit: true } }])).toBe(true)
    expect(canEditSomeSpace(undefined)).toBe(false)
  })

  it('keeps showing what was saved after a change fails part way', () => {
    const a = row({ id: 'a', spaces: [{ id: 'f', title: 'Finance' }] })
    const after = withApplied(
      [a],
      [
        { space: 'f', member: 'a', op: 'remove' },
        { space: 't', member: 'a', op: 'add' },
      ],
    )
    expect(after[0]?.spaces?.map((space) => space.id)).toEqual(['t'])
  })

  it('reads Kind from a link in any case', () => {
    expect(validateSearch({ kind: 'space' }).kind).toBe('Space')
    expect(validateSearch({ kind: 'ARTIFACT' }).kind).toBe('Artifact')
    expect(validateSearch({ kind: 'page' }).kind).toBe('Artifact')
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

  it('counts the artifacts a viewer can’t open next to the total', () => {
    expect(artifactCount(0)).toBe('No artifacts yet')
    expect(artifactCount(4, 1)).toBe('4 artifacts · 1 you can’t open')
    expect(artifactCount(2, 2)).toBe('2 artifacts you can’t open')
    expect(spaceFacts(row({ is_space: true, space_member_count: 4, space_locked_count: 1 }))).toBe(
      '4 artifacts · 1 you can’t open',
    )
  })

  it('greys out a space that is already inside the artifact being added', () => {
    const spaces = [
      { id: 'handbook', title: 'Handbook', capabilities: { edit: true } },
      {
        id: 'policies',
        title: 'Policies',
        spaces: [{ id: 'handbook' }],
        capabilities: { edit: true },
      },
      { id: 'travel', title: 'Travel', spaces: [{ id: 'policies' }], capabilities: { edit: true } },
    ]
    expect([...ancestorsOf('travel', spaces)].sort()).toEqual(['handbook', 'policies'])
    const handbook = row({ id: 'handbook', is_space: true })
    const options = spaceOptions(spaces, [handbook])
    const travel = options.find((option) => option.space.id === 'travel')
    expect(travel?.editable).toBe(false)
    expect(rowChange(travel!, 'off', [handbook])?.text).toBe('Already inside this one')
    expect(membershipOps(options, { travel: 'on' }, [handbook])).toEqual([])
  })

  it('names the change on the space page’s Add artifacts button and undoes in reverse', () => {
    expect(addArtifactsLabel([], true)).toBe('No changes')
    expect(addArtifactsLabel([{ id: 'a', title: 'A', op: 'add' }], false)).toBe('Add 1 artifact')
    expect(
      addArtifactsLabel(
        [
          { id: 'a', title: 'A', op: 'add' },
          { id: 'b', title: 'B', op: 'remove' },
        ],
        true,
      ),
    ).toBe('Add 1 artifact · remove 1')
    expect(
      undoOps([{ id: 'b', title: 'B', op: 'remove', position: 3, group_label: 'Methods' }]),
    ).toEqual([{ id: 'b', title: 'B', op: 'add', position: 3, group_label: 'Methods' }])
  })
})
