import { describe, expect, it } from 'vitest'
import { isStoredFileName, readableFileName } from './fileName'

const NOW = new Date(2026, 9, 22, 12)

describe('readableFileName', () => {
  it('names a stored upload by its kind and day', () => {
    const at = new Date(2026, 9, 22, 0, 59)
    expect(
      readableFileName('8bc844fd-679b-4259-8a60-e783c216b3d4-20261022-005932-1.png', {
        kind: 'Image',
        at,
        now: NOW,
      }),
    ).toBe(`Image uploaded ${at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`)
  })

  it('reads the kind from the extension when none is given', () => {
    expect(readableFileName('0123456789abcdef0123456789abcdef.pdf')).toBe('PDF upload')
  })

  it('reads the day from the upload stamp when no date is given', () => {
    expect(
      readableFileName('8bc844fd-679b-4259-8a60-e783c216b3d4-20261022-005932-1.png', { now: NOW }),
    ).toBe(
      `Image uploaded ${new Date(2026, 9, 22).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`,
    )
  })

  it('drops the upload stamp from a file the person named', () => {
    expect(readableFileName('sales-20261022-012515-1.csv')).toBe('sales.csv')
    expect(readableFileName('q3-board-pack-20261022-005932-12.pdf')).toBe('q3-board-pack.pdf')
  })

  it('calls a pasted clipboard file what it is', () => {
    expect(readableFileName('pasted-20261022-005932-1.png', { now: NOW })).toBe(
      `Image pasted ${new Date(2026, 9, 22).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`,
    )
  })

  it('keeps a name a person chose', () => {
    expect(readableFileName('Q3 board pack.pdf', { kind: 'PDF', at: NOW })).toBe(
      'Q3 board pack.pdf',
    )
    expect(isStoredFileName('pasted-20261022-005932-1.png')).toBe(false)
  })
})
