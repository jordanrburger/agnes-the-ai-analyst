import { describe, expect, it } from 'vitest'
import { graphEntries, rankGraphMatches } from './graphMatches'

const subject = (id: string, type: string, name: string, claims = 0) => ({
  id,
  type,
  attrs: { name },
  claim_count: claims,
})

describe('graph matches', () => {
  it('ranks an exact name first, then people and clients, then mentions', () => {
    const ranked = rankGraphMatches('pine', [
      subject('p', 'project', 'Pine rollout', 9),
      subject('c', 'client', 'Pinecrest', 1),
      subject('x', 'client', 'Pine', 0),
      subject('h', 'person', 'Pinewood Hal', 1),
    ])
    expect(ranked.map((s) => s.id)).toEqual(['x', 'h', 'c', 'p'])
  })

  it('describes each match with its type and mentions and links to the map', () => {
    const [entry] = graphEntries([subject('c1', 'client', 'Pinecrest Care', 2)], 'pine')
    expect(entry).toMatchObject({
      name: 'Pinecrest Care',
      description: 'Client · 2 mentions',
      detailPath: '/library?map=open&entity=c1',
    })
  })
})
