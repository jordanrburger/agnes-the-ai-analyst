export interface SpaTheme {
  colors?: Record<string, unknown>
  colorsDark?: Record<string, unknown>
  typography?: Record<string, unknown>
  radii?: Record<string, unknown>
  shadows?: Record<string, unknown>
}

export const SPA_TOKEN_SELECTOR =
  '#agnes-spa#agnes-spa, #agnes-spa#agnes-spa .tailwindcss-preflight, ' +
  '[data-agnes-spa-portal][data-agnes-spa-portal], ' +
  '[data-agnes-spa-portal][data-agnes-spa-portal] .tailwindcss-preflight, ' +
  'body > [role=toolbar][role=toolbar], ' +
  'body > [role=toolbar][role=toolbar] .tailwindcss-preflight, ' +
  '.tailwindcss-preflight.tailwindcss-preflight, ' +
  "[class~='tw:z-overlay'][class~='tw:z-overlay']"

const TYPOGRAPHY_VAR_NAMES: Record<string, string> = {
  fontFamily: '--font-sans',
  fontDisplay: '--font-display',
  fontMono: '--font-mono',
}

const kebab = (name: string): string => name.replace(/(?<!^)(?=[A-Z])/g, '-').toLowerCase()

function filled(group: Record<string, unknown> | undefined): [string, string][] {
  return Object.entries(group ?? {}).filter(
    (entry): entry is [string, string] => typeof entry[1] === 'string' && entry[1].trim() !== '',
  )
}

export function spaThemeCssVars(
  theme: SpaTheme,
  scheme: 'light' | 'dark' = 'light',
): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [name, value] of filled(scheme === 'dark' ? theme.colorsDark : theme.colors))
    out[`--${kebab(name)}`] = value
  for (const [name, value] of filled(theme.typography)) {
    const varName = TYPOGRAPHY_VAR_NAMES[name]
    if (varName) out[varName] = value
  }
  for (const [name, value] of filled(theme.radii)) out[`--radius-${kebab(name)}`] = value
  for (const [name, value] of filled(theme.shadows)) out[`--shadow-${kebab(name)}`] = value
  return out
}

export function spaThemeTokensCss(theme: SpaTheme, selector = SPA_TOKEN_SELECTOR): string {
  const block = (vars: Record<string, string>) =>
    Object.entries(vars)
      .map(([name, value]) => `${name}: ${value};`)
      .join(' ')
  const parts: string[] = []
  const light = spaThemeCssVars(theme, 'light')
  const dark = spaThemeCssVars(theme, 'dark')
  if (Object.keys(light).length) parts.push(`${selector} { ${block(light)} }`)
  if (Object.keys(dark).length) {
    const darkSelector = selector
      .split(',')
      .map((branch) => branch.trim())
      .filter(Boolean)
      .map((branch) => `[data-theme="dark"] ${branch}`)
      .join(', ')
    parts.push(`${darkSelector} { ${block(dark)} }`)
  }
  return parts.join('\n')
}
