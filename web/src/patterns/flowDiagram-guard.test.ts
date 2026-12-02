import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { CARD_TYPE, cardHeight, cardTypeVars } from './flowLayout'

const SRC = join(__dirname, '..')

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'api' ? [] : sources(path)
    return /\.(ts|tsx)$/.test(name) && !/\.(test|stories)\./.test(name) ? [path] : []
  })
}

describe('FlowDiagram loading', () => {
  it('is never statically imported and is not in the patterns barrel', () => {
    const offenders = sources(SRC).filter((path) =>
      /^\s*(import|export)\b[^\n(]*\bfrom\s+['"][^'"]*\/FlowDiagram['"]/m.test(
        readFileSync(path, 'utf8'),
      ),
    )
    expect(
      offenders,
      'FlowDiagram brings React Flow into the chunk it is imported from; load it with React.lazy(() => import(...)).',
    ).toEqual([])
  })
})

function rule(css: string, selector: string): string {
  const start = css.indexOf(`\n${selector} {`)
  expect(start, `${selector} is missing from FlowDiagram.css`).toBeGreaterThan(-1)
  return css.slice(start, css.indexOf('}', start))
}

describe('FlowDiagram card text', () => {
  const css = readFileSync(join(__dirname, 'FlowDiagram.css'), 'utf8')

  it('takes its spacing and line heights from the metrics the layout reserves the card height with', () => {
    const t = CARD_TYPE
    const drawn =
      2 * (t.padY + t.border) +
      t.kindLine +
      t.gap +
      t.titleLines * t.titleLine +
      t.gap +
      t.detailLine
    expect(
      cardHeight({ kindLabel: 'Agnes data', detail: 'Run a fixed query' }),
    ).toBeGreaterThanOrEqual(drawn)
    expect(cardTypeVars()).toEqual({
      '--flow-card-pad-y': `${t.padY}px`,
      '--flow-card-gap': `${t.gap}px`,
      '--flow-kind-line': `${t.kindLine}px`,
      '--flow-title-line': `${t.titleLine}px`,
      '--flow-detail-line': `${t.detailLine}px`,
    })
    expect(rule(css, '.flow-diagram__node')).toContain('padding: var(--flow-card-pad-y) 12px;')
    expect(rule(css, '.flow-diagram__node')).toContain(`border: ${t.border}px solid`)
    expect(rule(css, '.flow-diagram__text')).toContain('gap: var(--flow-card-gap);')
    expect(rule(css, '.flow-diagram__text')).toContain('overflow: hidden;')
    const kind = rule(css, '.flow-diagram__kind')
    expect(kind).toContain('line-height: var(--flow-kind-line);')
    expect(kind).toContain('white-space: nowrap;')
    const title = rule(css, '.flow-diagram__title')
    expect(title).toContain('line-height: var(--flow-title-line);')
    expect(title).toContain(`-webkit-line-clamp: ${t.titleLines};`)
    expect(title).toContain('overflow-wrap: anywhere;')
    const detail = rule(css, '.flow-diagram__detail')
    expect(detail).toContain('line-height: var(--flow-detail-line);')
    expect(detail).toContain('white-space: nowrap;')
    for (const part of [kind, title, detail]) expect(part).toContain('flex: none;')
  })
})
