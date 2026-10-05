import { ThemeProvider } from '@keboola/design'
import { cleanup, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import fixture from './spa-brand-theme.fixture.json'

// Proves app/branding.py::spa_theme_css_vars is not a hand-maintained guess at
// @keboola/design's (unexported) internal tokensToCssVars — it agrees with
// what mounting the REAL ThemeProvider actually writes to
// document.documentElement, for the same fixture tests/test_branding.py reads.
// A future @keboola/design upgrade that renames or drops a token fails HERE,
// on the JS side, rather than silently diverging from the Python mirror.

const BRAND_ID = 'fixture'
const brands = [{ id: BRAND_ID, name: 'Fixture', shell: 'sidebar' as const, theme: fixture.theme }]

afterEach(cleanup)

// Every custom property ThemeProvider wrote, not just the fixture's names: a
// design-system upgrade that ADDS a token must fail here too, or the Python
// mirror would silently never emit it.
function readVars(): Record<string, string> {
  const style = document.documentElement.style
  const out: Record<string, string> = {}
  for (const name of Array.from(style)) {
    if (!name.startsWith('--')) continue
    const value = style.getPropertyValue(name).trim()
    if (value) out[name] = value
  }
  return out
}

describe('ThemeProvider vs. app/branding.py::spa_theme_css_vars', () => {
  it('writes the fixture light expectations to document.documentElement', () => {
    render(
      <ThemeProvider brands={brands} defaultBrandId={BRAND_ID} defaultScheme="light">
        <div />
      </ThemeProvider>,
    )
    expect(readVars()).toEqual(fixture.expectedLightVars)
  })

  it('writes the fixture dark expectations to document.documentElement', () => {
    render(
      <ThemeProvider brands={brands} defaultBrandId={BRAND_ID} defaultScheme="dark">
        <div />
      </ThemeProvider>,
    )
    expect(readVars()).toEqual(fixture.expectedDarkVars)
  })
})
