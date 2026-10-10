import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { exportedComponents, patternModules } from './stories-coverage.test'

const PATTERNS = __dirname

describe('pattern catalogue', () => {
  it('names every exported pattern component', () => {
    const catalogue = readFileSync(join(PATTERNS, 'README.md'), 'utf8')
    const missing = patternModules(readdirSync(PATTERNS)).flatMap((name) =>
      exportedComponents(readFileSync(join(PATTERNS, name), 'utf8'))
        .filter((component) => !new RegExp(`\\b${component}\\b`).test(catalogue))
        .map((component) => `${component} (${name})`),
    )
    expect(
      missing,
      `web/src/patterns/README.md is the map agents read before planning a page; add a row for: ${missing.join(', ')}`,
    ).toEqual([])
  })
})
