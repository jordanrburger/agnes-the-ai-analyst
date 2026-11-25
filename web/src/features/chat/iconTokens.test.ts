import { describe, expect, it } from 'vitest'
import { repairIconTokens } from './iconTokens'

describe('repairIconTokens', () => {
  it('closes an icon token the model ended with bold markers instead of a backtick', () => {
    expect(repairIconTokens('### `icon:list-checks** Co zbývá')).toBe(
      '### `icon:list-checks` Co zbývá',
    )
  })

  it('keeps the bold the model meant when it closes it later on the line', () => {
    expect(repairIconTokens('`icon:list-checks** Co zbývá**')).toBe(
      '`icon:list-checks` **Co zbývá**',
    )
  })

  it('closes an icon token followed by a space', () => {
    expect(repairIconTokens('`icon:database Catalog')).toBe('`icon:database` Catalog')
  })

  it('leaves a closed code span that only starts with an icon name as written', () => {
    for (const span of [
      '`icon:database Catalog`',
      '``icon:database `x` Catalog``',
      'Run `icon:x y` then `icon:z`',
    ]) {
      expect(repairIconTokens(span)).toBe(span)
    }
  })

  it('leaves well-formed tokens, code fences and a token still arriving alone', () => {
    const fine = '`icon:database` **Catalog**\n\n```md\n`icon:list-checks** in code\n```'
    expect(repairIconTokens(fine)).toBe(fine)
    expect(repairIconTokens('Working on `icon:list-che')).toBe('Working on `icon:list-che')
  })
})
