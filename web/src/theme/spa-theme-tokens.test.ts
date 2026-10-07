import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import fixture from './spa-brand-theme.fixture.json'
import { SPA_TOKEN_SELECTOR, spaThemeCssVars, spaThemeTokensCss } from './spa-theme-tokens'

describe('spaThemeCssVars mirrors app/branding.py::spa_theme_css_vars', () => {
  it('produces the fixture light and dark expectations', () => {
    expect(spaThemeCssVars(fixture.theme, 'light')).toEqual(fixture.expectedLightVars)
    expect(spaThemeCssVars(fixture.theme, 'dark')).toEqual(fixture.expectedDarkVars)
  })

  it('scopes to the same selector the shell uses', () => {
    const branding = readFileSync(join(__dirname, '../../../app/branding.py'), 'utf8')
    const pySelector = /SPA_TOKEN_SELECTOR: Final = \(\s*((?:"[^"]*"\s*)+)\)/.exec(branding)?.[1]
    expect(
      pySelector
        ?.match(/"([^"]*)"/g)
        ?.map((s) => s.slice(1, -1))
        .join(''),
    ).toBe(SPA_TOKEN_SELECTOR)
  })

  it('prefixes every selector branch for dark mode', () => {
    const css = spaThemeTokensCss({ colorsDark: { background: '0 0 0' } })
    expect(css).toBe(
      SPA_TOKEN_SELECTOR.split(', ')
        .map((b) => `[data-theme="dark"] ${b}`)
        .join(', ') + ' { --background: 0 0 0; }',
    )
  })
})
