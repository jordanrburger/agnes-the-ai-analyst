import { describe, expect, it } from 'vitest'
import { userBlocks } from '../userBlocks'
import { splitViewContext, withViewContext } from './viewContext'

describe('view context line', () => {
  it('round-trips through the sent text', () => {
    const sent = withViewContext('Compare the second and third', {
      title: 'Hosting “options”',
      state: 'picked “Data app”;\nRegion: CZ',
    })
    expect(
      sent.startsWith('[Your view of “Hosting "options"”: picked “Data app”; Region: CZ]\n\n'),
    ).toBe(true)
    expect(splitViewContext(sent)).toEqual({
      view: { title: 'Hosting "options"', state: 'picked “Data app”; Region: CZ' },
      question: 'Compare the second and third',
    })
  })

  it('sends the text unchanged without a view or state', () => {
    expect(withViewContext('Hi', null)).toBe('Hi')
    expect(withViewContext('Hi', { title: 'X', state: '  ' })).toBe('Hi')
  })

  it('shows as a chip, not as text, on the sent message', () => {
    const blocks = userBlocks(withViewContext('Why?', { title: 'Revenue', state: 'Region: CZ' }))
    expect(blocks.view).toEqual({ title: 'Revenue', state: 'Region: CZ' })
    expect(blocks.question).toBe('Why?')
  })
})
