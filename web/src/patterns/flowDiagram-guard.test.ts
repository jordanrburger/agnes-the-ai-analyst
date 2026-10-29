import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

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
