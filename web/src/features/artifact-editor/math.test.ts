import { describe, expect, it } from 'vitest'
import { collapseBlankRuns, findRefusal, tidyProse } from './guard'
import {
  formulaProblem,
  matchBlockMath,
  matchInlineMath,
  mathSpans,
  normalizeFormula,
} from './math'

function texts(unit: string): string[] {
  return mathSpans(unit).map((span) => unit.slice(span.from, span.to))
}

describe('the formula dialect', () => {
  it.each([
    ['$5 and $10', []],
    ['$a*b*c$', ['$a*b*c$']],
    ['\\$x$', []],
    ['$x$2', []],
    ['5$x$', []],
    ['$a $b$', ['$b$']],
    ['$a$$b$', ['$a$', '$b$']],
    ['$$a$ b$$', ['$$a$ b$$']],
    ['\\(x^2\\) and \\[y\\]', ['\\(x^2\\)', '\\[y\\]']],
    ['\\\\(x\\\\)', []],
    ['$a\\$b$', ['$a\\$b$']],
    ['$a\nb$', ['$a\nb$']],
    ['open $x and no close', []],
  ])('reads %j', (unit, expected) => {
    expect(texts(unit)).toEqual(expected)
  })

  it('reads a display block only at the start of a line', () => {
    expect(matchBlockMath('$$\na\n$$\n\ntext')?.raw).toBe('$$\na\n$$')
    expect(matchBlockMath('$$a$$ (1)')).toBeNull()
    expect(matchBlockMath('    $$a$$')).toBeNull()
    expect(matchBlockMath('$$\na\n\nb\n$$')).toBeNull()
    expect(matchInlineMath('$$x$$', 0, '')?.display).toBe(true)
  })

  it('wraps bare TeX and checks a formula before it is applied', () => {
    expect(normalizeFormula('x^2', false)).toBe('$x^2$')
    expect(normalizeFormula('x^2', true)).toBe('$$x^2$$')
    expect(normalizeFormula('\\(x\\)', true)).toBe('\\(x\\)')
    expect(formulaProblem('$a|b$', true)).not.toBeNull()
    expect(formulaProblem('$a\\mid b$', true)).toBeNull()
    expect(formulaProblem('$a\n\nb$', false)).not.toBeNull()
    expect(formulaProblem('$a$ and $b$', false)).not.toBeNull()
  })
})

describe('the guards leave formulas alone', () => {
  it('does not tidy the TeX inside a formula', () => {
    expect(tidyProse('Use $a\\_b$ and a\\_b and $x &amp; y$')).toBe(
      'Use $a\\_b$ and a_b and $x &amp; y$',
    )
    expect(tidyProse('$$\na\\_b &amp; c\n$$')).toBe('$$\na\\_b &amp; c\n$$')
    expect(tidyProse('`a &amp; $b$ &amp;` &amp; x')).toBe('`a &amp; $b$ &amp;` & x')
  })

  it('keeps a multi-line formula when blank runs collapse', () => {
    expect(collapseBlankRuns('a\n\n\n$$\nx\ny\n$$\n\n\nb')).toBe('a\n\n$$\nx\ny\n$$\n\nb')
  })

  it('checks only the text outside formulas', () => {
    expect(findRefusal('Sizes $a<b$ and $a<b>c$ hold')).toBeNull()
    expect(findRefusal('$$\na<b>c &copy;\n$$')).toBeNull()
    expect(findRefusal('$a<b>c$ and <b>x</b>')).not.toBeNull()
    expect(findRefusal('$x$ and caf&eacute;')).not.toBeNull()
  })
})
