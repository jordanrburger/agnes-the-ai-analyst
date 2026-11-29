import { describe, expect, it } from 'vitest'
import { dataReach, parseDisclosures } from './activationSummary'

const table = (value: string, label: string) => ({ kind: 'agnes_table', value, label })

describe('dataReach', () => {
  it('lists each source once by name and each artifact with who can open it', () => {
    const items = parseDisclosures({
      acknowledgements: [
        {
          acknowledgement_id: 'ack-1',
          text: 'one',
          destination: { kind: 'artifact', value: 'art-1' },
          destination_title: 'Weekly CFO brief',
          destination_sharing: { level: 'groups', groups: ['Finance'], people: null },
          sources: [table('t1', 'ax_margin_monthly'), table('t2', 'ax_freight_costs')],
        },
        {
          acknowledgement_id: 'ack-2',
          text: 'two',
          destination: { kind: 'artifact', value: 'art-2' },
          sources: [table('t1', 'ax_margin_monthly')],
        },
      ],
    })
    const reach = dataReach(items, new Map())
    expect(reach?.sources.map((source) => [source.name, source.id])).toEqual([
      ['ax_margin_monthly', 't1'],
      ['ax_freight_costs', 't2'],
    ])
    expect(reach?.places.map((place) => [place.name, place.hidden, place.sharing?.groups])).toEqual(
      [
        ['Weekly CFO brief', false, ['Finance']],
        ["An artifact you can't open", true, undefined],
      ],
    )
    expect(reach).toMatchObject({
      sourcesLead: 'The workflow reads',
      sourcesCount: '2 tables',
      placesCount: '2 artifacts',
      exposure: 'Anyone who can open these artifacts could read that data.',
      foldLabel: 'Which tables reach which artifact',
      confirm: 'I understand that data from these tables may appear in these artifacts.',
    })
  })

  it('words mixed kinds generally and names a list of people by its step title', () => {
    const items = parseDisclosures({
      acknowledgements: [
        {
          acknowledgement_id: 'ack-1',
          text: 'one',
          destination: { kind: 'email', value: 'data:find_people' },
          sources: [
            { kind: 'web', value: 'example.com', label: 'example.com' },
            table('t1', 'orders'),
          ],
        },
        {
          acknowledgement_id: 'ack-2',
          text: 'two',
          destination: { kind: 'slack_channel', value: '#ops' },
          sources: [table('t1', 'orders')],
        },
      ],
    })
    const reach = dataReach(items, new Map([['find_people', 'Find the account owners']]))
    expect(reach?.places.map((place) => place.name)).toEqual([
      'People that Find the account owners finds',
      '#ops',
    ])
    expect(reach).toMatchObject({
      sourcesLead: 'The workflow reads data from',
      sourcesCount: '2 sources',
      placesCount: '2 places',
      confirm: 'I understand that data from these sources may appear in these places.',
    })
  })

  it('falls back to the sentences when a destination is missing', () => {
    const items = parseDisclosures({
      acknowledgements_required: [{ pair_id: 'pair-1', text: 'Support Desk reaches #ops' }],
    })
    expect(items).toEqual([
      { id: 'pair-1', text: 'Support Desk reaches #ops', destination: null, sources: [] },
    ])
    expect(dataReach(items, new Map())).toBeNull()
  })
})
