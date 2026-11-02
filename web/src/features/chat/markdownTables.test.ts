import { describe, expect, it } from 'vitest'
import { splitMarkdownTables } from './markdownTables'

describe('splitMarkdownTables', () => {
  it('draws a pipe table as a grid and keeps the text around it', () => {
    const text = [
      '# Orders',
      '',
      '| region | revenue |',
      '| --- | ---: |',
      '| EU | 12 \\| 13 |',
      '| US | 20 |',
      '',
      'Source: CRM.',
    ].join('\n')
    expect(splitMarkdownTables(text)).toEqual([
      { kind: 'text', text: '# Orders\n' },
      {
        kind: 'table',
        head: ['region', 'revenue'],
        rows: [
          ['EU', '12 | 13'],
          ['US', '20'],
        ],
        clipped: false,
      },
      { kind: 'text', text: '\nSource: CRM.' },
    ])
  })

  it('leaves text with a stray pipe as one text block', () => {
    expect(splitMarkdownTables('a | b\nno delimiter')).toEqual([
      { kind: 'text', text: 'a | b\nno delimiter' },
    ])
  })
})
