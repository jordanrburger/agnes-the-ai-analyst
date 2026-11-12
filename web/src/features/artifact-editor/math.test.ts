import { afterEach, describe, expect, it, vi } from 'vitest'
import { collapseBlankRuns, findRefusal, tidyProse } from './guard'
import {
  formulaProblem,
  inlineMathSpans,
  matchBlockMath,
  matchBracketBlock,
  matchInlineMath,
  pickNonce,
  normalizeFormula,
} from './math'
import { formulaPrefixes } from './mathSerialize'

function texts(unit: string): string[] {
  return inlineMathSpans(unit).map((span) => unit.slice(span.from, span.to))
}

describe('the formula dialect', () => {
  it.each([
    ['$5 and $10', []],
    ['$a*b*c$', ['$a*b*c$']],
    ['\\$x$', []],
    ['$x$2', []],
    ['5$x$', []],
    ['$x$ costs 5', ['$x$']],
    ['costs 5$x$', []],
    ['$a $b$', ['$b$']],
    ['$a$$b$', ['$a$', '$b$']],
    ['$$a$ b$$', ['$$a$ b$$']],
    ['\\(x^2\\) and \\[y\\]', ['\\(x^2\\)', '\\[y\\]']],
    ['\\( \\) and \\[  \\]', []],
    ['\\\\(x\\\\)', []],
    ['$a\\$b$', ['$a\\$b$']],
    ['$a\nb$', ['$a\nb$']],
    ['open $x and no close', []],
    ['\u2474$x$', []],
    ['Value $a `code` b$ end', ['$a `code` b$']],
    ['`code $a` and $b$', ['$b$']],
    ['$x$\u{1D7D9}', []],
    ['\u{1F4A1}$x$', ['$x$']],
    ['![alt $x$](a.png) $y$', ['$y$']],
    ['[a](http://e.test/$x$/$y$) $z$', ['$z$']],
    ['<a href="$x$">$y$</a>', ['$y$']],
  ])('reads %j', (unit, expected) => {
    expect(texts(unit)).toEqual(expected)
  })

  it('reads a display block only at the start of a line and keeps its exact source', () => {
    expect(matchBlockMath('$$\na\n$$\n\ntext')?.raw).toBe('$$\na\n$$')
    expect(matchBlockMath('$$\n  a\\_b\n  $$')?.raw).toBe('$$\n  a\\_b\n  $$')
    expect(matchBlockMath('  $$\n  x\n  $$')?.raw).toBe('  $$\n  x\n  $$')
    expect(matchBlockMath('$$a$$ (1)')).toBeNull()
    expect(matchBlockMath('    $$a$$')).toBeNull()
    expect(matchBlockMath('$$\na\n\nb\n$$')).toBeNull()
    expect(matchInlineMath('$$x$$', 0, '')?.display).toBe(true)
  })

  it('reads a bracket display block like the server', () => {
    expect(matchBracketBlock('\\[x\\]')?.raw).toBe('\\[x\\]')
    expect(matchBracketBlock('\\[\n- x\n\\]\nrest')?.raw).toBe('\\[\n- x\n\\]')
    expect(matchBracketBlock('\\[x\\] and more')).toBeNull()
    expect(matchBracketBlock('\\[\nx\n\ny\n\\]')).toBeNull()
    expect(matchBracketBlock('\\[ \\]')).toBeNull()
    expect(matchBracketBlock('\\[\nx')).toBeNull()
  })

  it('wraps bare TeX in the chosen kind and checks a formula before it is applied', () => {
    expect(normalizeFormula('x^2', false)).toBe('$x^2$')
    expect(normalizeFormula('x^2', true)).toBe('$$x^2$$')
    expect(normalizeFormula('$x$', true)).toBe('$$x$$')
    expect(normalizeFormula('$$x$$', false)).toBe('$x$')
    expect(normalizeFormula('\\(x\\)', false)).toBe('\\(x\\)')
    expect(normalizeFormula('\\[x\\]', true)).toBe('\\[x\\]')
    expect(formulaProblem('$a|b$', true, false)).not.toBeNull()
    expect(formulaProblem('$a\\mid b$', true, false)).toBeNull()
    expect(formulaProblem('$a\n\nb$', false, false)).not.toBeNull()
    expect(formulaProblem('$a$ and $b$', false, false)).not.toBeNull()
    expect(formulaProblem('$x$', false, true)).not.toBeNull()
    expect(formulaProblem('$$x$$', false, true)).toBeNull()
    expect(formulaProblem('$$x\ny$$', false, true, true)).toBeNull()
    expect(formulaProblem('$$x %c\ny$$', false, true, true)).toContain('% comment')
    expect(formulaProblem('$$x %c\ny$$', false, true, false)).toBeNull()
    expect(formulaProblem('$$50\\%\ny$$', false, true, true)).toBeNull()
    expect(formulaProblem('$$a\\\\%c\ny$$', false, true, true)).toContain('% comment')
    expect(formulaProblem('$$x$$', false, true, true)).toBeNull()
  })

  it('finds a multi-line formula only with one exact container prefix', () => {
    const found = (text: string, raw: string) => [...formulaPrefixes(text, raw)]
    expect(found('1. item\n\n   $$\n   x\n   $$\n', '$$\nx\n$$')).toEqual(['   '])
    expect(found('> $$\n> x\n> $$', '$$\nx\n$$')).toEqual(['> '])
    expect(found('$$\nx\n$$', '$$\n  x\n$$')).toEqual([])
    expect(found('$$\nx\n  $$', '$$\nx\n$$')).toEqual([])
    expect(found('$$\nx\n$$', '$$\nx\n  $$')).toEqual([])
    expect(found('- $$\n    x\n  $$\n', '$$\n  x\n$$')).toEqual(['  '])
    expect(found('- $$\n  x\n  $$\n', '$$\n  x\n$$')).toEqual([])
    expect(found('text $a\n b$ more', '$a\n b$')).toEqual([''])
  })

  it('leaves a scheme link and an angle autolink as links, like the server', () => {
    expect(texts('https://example.com/$x$')).toEqual([])
    expect(texts('see https://example.com/a$x$b ok $y$')).toEqual(['$y$'])
    expect(texts('<https://example.com/$x$>')).toEqual([])
    expect(texts('www.example.com/$x$')).toEqual(['$x$'])
    expect(texts('HTTPS://example.com/$x$')).toEqual([])
  })

  describe('nonces', () => {
    afterEach(() => vi.restoreAllMocks())

    it('ends with a nonce that is absent even when every random attempt collides', () => {
      vi.spyOn(Math, 'random').mockReturnValue(0.123456789)
      const first = pickNonce('')
      const source = `${first} ${first}0 ${first}1`
      const nonce = pickNonce(source)
      expect(source.includes(nonce)).toBe(false)
    })

    it('still ends when the random source always returns zero', () => {
      vi.spyOn(Math, 'random').mockReturnValue(0)
      const zero = '000000000000'
      const source = [zero, `${zero}0`, `${zero}1`, `${zero}2`].join(' ')
      expect(source.includes(pickNonce(source))).toBe(false)
    })
  })
})

describe('the guards leave formulas alone', () => {
  it('does not tidy the TeX inside a formula', () => {
    expect(tidyProse('Use $a\\_b$ and a\\_b and $x &amp; y$')).toBe(
      'Use $a\\_b$ and a_b and $x &amp; y$',
    )
    expect(tidyProse('$$\na\\_b &amp; c\n$$')).toBe('$$\na\\_b &amp; c\n$$')
    expect(tidyProse('$$\na\\_b\n$$\n2')).toBe('$$\na\\_b\n$$\n2')
    expect(tidyProse('`a &amp; $b$ &amp;` &amp; x')).toBe('`a &amp; $b$ &amp;` & x')
  })

  it('keeps a multi-line formula when blank runs collapse', () => {
    expect(collapseBlankRuns('a\n\n\n$$\nx\ny\n$$\n\n\nb')).toBe('a\n\n$$\nx\ny\n$$\n\nb')
  })

  it('checks only the text outside formulas', () => {
    expect(findRefusal('Sizes $a<b$ and $a<b>c$ hold')).toBeNull()
    expect(findRefusal('$$\na<b>c &copy;\n$$')).toBeNull()
    expect(findRefusal('$$\na<b>c\n$$\n2')).toBeNull()
    expect(findRefusal('\\[\na<b>c\n\\]')).toBeNull()
    expect(findRefusal('$a<b>c$ and <b>x</b>')).not.toBeNull()
    expect(findRefusal('$x$ and caf&eacute;')).not.toBeNull()
  })
})
