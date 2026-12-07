import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import postcss, { type Declaration, type Root, Rule } from 'postcss'
import { describe, expect, it } from 'vitest'
import rawBaseline from './stylesheet-tokens-baseline.json'

export type TokenRule = 'hover-background' | 'disabled-opacity' | 'radius' | 'focus-outline'

export interface Offence {
  rule: TokenRule
  file: string
  selector: string
  value: string
}

interface Exception {
  rule: string
  file: string
  selector: string
  reason: string
}

interface Baseline {
  debt: Record<TokenRule, Record<string, number>>
  exceptions: Exception[]
}

const baseline: Baseline = rawBaseline

const REPO = join(__dirname, '..', '..', '..')
const ROOTS = ['web/src', 'app/web/static/css']
const FOUNDATION = new Set([
  'app/web/static/css/design-tokens.css',
  'app/web/static/css/look-next.css',
])

const TOKENS: Record<TokenRule, RegExp> = {
  'hover-background': /^--ds-state-(hover|hover-solid|pressed)$/,
  'disabled-opacity': /^--ds-disabled-opacity$/,
  radius: /^--ds-radius-[\w-]+$/,
  'focus-outline': /^--ds-focus-outline$/,
}

const HOVER_KEYWORDS = new Set(['transparent', 'none', 'inherit', 'initial', 'unset', 'revert'])
const RADIUS_KEYWORDS = new Set(['0', '0px', '50%', 'inherit', 'initial', 'unset', 'revert'])
const RADIUS_PROP = /^(-webkit-)?border(-(top|bottom|start|end)-(left|right|start|end))?-radius$/
const DISABLED_SELECTOR = /:disabled|\[(aria-|data-)?disabled|[._-]disabled\b/
const OUTLINE_REMOVED = /^(none|0|0px)$/

const varNames = (value: string): string[] =>
  [...value.matchAll(/var\(\s*(--[\w-]+)/g)].flatMap((match) => (match[1] ? [match[1]] : []))

const normalise = (selector: string): string => selector.replace(/\s+/g, ' ').trim()

const withoutNegations = (selector: string): string =>
  selector
    .replace(/:not\((?:[^()]|\([^()]*\))*\)/g, '')
    .replace(/\[[^\]]*=\s*['"]?false['"]?\s*\]/g, '')

const hoverSelector = (selector: string): boolean => withoutNegations(selector).includes(':hover')

const disabledSelector = (selector: string): boolean =>
  DISABLED_SELECTOR.test(withoutNegations(selector))

type Definitions = { values: Map<string, string[]>; foundation: Set<string> }

const customProperties = (sheets: { file: string; root: Root }[]): Definitions => {
  const values = new Map<string, string[]>()
  const foundation = new Set<string>()
  sheets.forEach(({ file, root }) =>
    root.walkDecls(/^--/, (decl) => {
      if (FOUNDATION.has(file)) foundation.add(decl.prop)
      else values.set(decl.prop, [...(values.get(decl.prop) ?? []), decl.value])
    }),
  )
  return { values, foundation }
}

const isFoundationToken = (token: RegExp, defs: Definitions, name: string): boolean =>
  token.test(name) && !defs.values.has(name)

const resolvingNames = (token: RegExp, defs: Definitions): Set<string> => {
  const names = new Set([...defs.foundation].filter((name) => isFoundationToken(token, defs, name)))
  const grow = (): boolean => {
    const added = [...defs.values.entries()].filter(
      ([name, values]) =>
        !names.has(name) &&
        values.every((value) =>
          varNames(value).some((ref) => isFoundationToken(token, defs, ref) || names.has(ref)),
        ),
    )
    added.forEach(([name]) => names.add(name))
    return added.length > 0
  }
  while (grow());
  return names
}

const usesToken = (value: string, token: RegExp, defs: Definitions, names: Set<string>): boolean =>
  varNames(value).some((name) => isFoundationToken(token, defs, name) || names.has(name))

const ownRule = (decl: Declaration): Rule | undefined =>
  decl.parent instanceof Rule ? decl.parent : undefined

const removesOutline = (decl: Declaration): boolean => {
  const value = decl.value.trim().toLowerCase()
  return (
    (decl.prop === 'outline' && OUTLINE_REMOVED.test(value)) ||
    (decl.prop === 'outline-style' && value === 'none') ||
    (decl.prop === 'outline-width' && /^0(px)?$/.test(value))
  )
}

const focusBase = (selector: string): string =>
  normalise(selector.replace(/:focus(-visible)?/g, ''))

const removesOnlyPointerFocus = (selectors: string[]): boolean =>
  selectors
    .filter((selector) => selector.includes(':focus'))
    .every((selector) => selector.includes(':not(:focus-visible)'))

const keepsRestingBackground = (selectors: string[]): boolean => {
  const listed = new Set(selectors.map(normalise))
  return selectors
    .filter(hoverSelector)
    .every((selector) => listed.has(normalise(selector.replaceAll(':hover', ''))))
}

export const tokenOffences = (sheets: { file: string; css: string }[]): Offence[] => {
  const parsed = sheets.map(({ file, css }) => ({ file, root: postcss.parse(css) }))
  const defs = customProperties(parsed)
  const names: Record<TokenRule, Set<string>> = {
    'hover-background': resolvingNames(TOKENS['hover-background'], defs),
    'disabled-opacity': resolvingNames(TOKENS['disabled-opacity'], defs),
    radius: resolvingNames(TOKENS.radius, defs),
    'focus-outline': resolvingNames(TOKENS['focus-outline'], defs),
  }
  const uses = (rule: TokenRule, value: string) => usesToken(value, TOKENS[rule], defs, names[rule])
  const visibleRings = new Set<string>()
  parsed.forEach(({ root }) =>
    root.walkDecls((decl) => {
      const rule = ownRule(decl)
      if (rule && uses('focus-outline', decl.value))
        rule.selectors
          .filter((selector) => selector.includes(':focus-visible'))
          .forEach((selector) => visibleRings.add(focusBase(selector)))
    }),
  )
  const ringedElsewhere = (selectors: string[]): boolean =>
    selectors
      .filter((selector) => selector.includes(':focus'))
      .every((selector) => visibleRings.has(focusBase(selector)))

  return parsed.flatMap(({ file, root }) => {
    const found: Offence[] = []
    const add = (rule: TokenRule, selector: string, value: string) =>
      found.push({ rule, file, selector: normalise(selector), value: normalise(value) })

    root.walkDecls((decl) => {
      const rule = ownRule(decl)
      if (!rule) return
      const value = decl.value.trim()
      const lower = value.toLowerCase()
      if (
        (decl.prop === 'background' || decl.prop === 'background-color') &&
        hoverSelector(rule.selector) &&
        !keepsRestingBackground(rule.selectors) &&
        !HOVER_KEYWORDS.has(lower) &&
        !uses('hover-background', value)
      )
        add('hover-background', rule.selector, value)
      if (
        decl.prop === 'opacity' &&
        disabledSelector(rule.selector) &&
        parseFloat(value) !== 1 &&
        !uses('disabled-opacity', value)
      )
        add('disabled-opacity', rule.selector, value)
      if (
        RADIUS_PROP.test(decl.prop) &&
        !lower
          .split(/\s*\/\s*|\s+(?![^(]*\))/)
          .every((part) => RADIUS_KEYWORDS.has(part) || uses('radius', part))
      )
        add('radius', rule.selector, value)
    })

    root.walkRules((rule) => {
      if (!rule.selector.includes(':focus')) return
      const decls = rule.nodes.filter((node): node is Declaration => node.type === 'decl')
      const removal = decls.find(removesOutline)
      if (
        removal &&
        !decls.some((decl) => uses('focus-outline', decl.value)) &&
        !removesOnlyPointerFocus(rule.selectors) &&
        !ringedElsewhere(rule.selectors)
      )
        add('focus-outline', rule.selector, `${removal.prop}: ${removal.value}`)
    })

    return found
  })
}

const stylesheets = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) return stylesheets(full)
    return name.endsWith('.css') ? [full] : []
  })

const sheets = ROOTS.flatMap((root) => stylesheets(join(REPO, root))).map((full) => ({
  file: relative(REPO, full).split('\\').join('/'),
  css: readFileSync(full, 'utf8'),
}))

const exceptionKey = ({ rule, file, selector }: { rule: string; file: string; selector: string }) =>
  `${rule} ${file} ${selector}`

const allOffences = tokenOffences(sheets)
const excepted = new Set(baseline.exceptions.map(exceptionKey))
const debt = allOffences.filter((offence) => !excepted.has(exceptionKey(offence)))

const counts = (offences: Offence[]): Record<TokenRule, Record<string, number>> =>
  offences.reduce<Record<TokenRule, Record<string, number>>>(
    (acc, { rule, file }) => ({
      ...acc,
      [rule]: { ...acc[rule], [file]: (acc[rule]?.[file] ?? 0) + 1 },
    }),
    { 'hover-background': {}, 'disabled-opacity': {}, radius: {}, 'focus-outline': {} },
  )

const current = counts(debt)
const RULE_NAMES: TokenRule[] = ['hover-background', 'disabled-opacity', 'radius', 'focus-outline']

const RULES =
  'Hover is var(--ds-state-hover), disabled is var(--ds-disabled-opacity), a corner is a --ds-radius-* token, ' +
  'and a :focus rule that removes the outline draws var(--ds-focus-outline). See D21 in .claude/rules/frontend-decisions.md. ' +
  'A deliberate exception goes in stylesheet-tokens-baseline.json under "exceptions" with its reason.'

describe('state and radius tokens in stylesheets: D21 guard', () => {
  it('spots each literal that bypasses a D21 token, and nothing else', () => {
    const rules = (css: string) =>
      tokenOffences([{ file: 'x.css', css }]).map(({ rule, value }) => `${rule}: ${value}`)
    expect(
      rules(`
        :root { --row-hover: var(--ds-state-hover); --tile: 12px }
        .a:hover { background: #eee }
        .b:hover { background: var(--row-hover) }
        .c:hover { background-color: transparent }
        .c[data-selected], .c[data-selected]:hover { background: var(--ds-state-selected-bg) }
        .d:disabled { opacity: 0.6 }
        .e[aria-disabled='true'] { opacity: var(--ds-disabled-opacity) }
        .f { border-radius: 8px }
        .g { border-radius: var(--tile) }
        .h { border-radius: var(--ds-radius-card); border-top-left-radius: 0 }
        .i:focus-visible { outline: none }
        .j:focus-visible { outline: none; box-shadow: 0 0 0 2px var(--ds-focus-outline) }
        .k:focus:not(:focus-visible) { outline: 0 }
        :root { --ds-radius-mine: 7px }
        .l:not(:hover) { background: #fff }
        .m:not(:disabled), .m[aria-disabled='false'] { opacity: 0.5 }
        .m:disabled { opacity: 1.0 }
        .n { border-radius: var(--ds-radius-mine) }
        .o { -webkit-border-radius: var(--ds-radius-card) 8px }
        .p:focus { outline: none }
        .p:focus-visible { outline: var(--ds-focus-outline) }
      `),
    ).toEqual([
      'hover-background: #eee',
      'disabled-opacity: 0.6',
      'radius: 8px',
      'radius: var(--tile)',
      'radius: var(--ds-radius-mine)',
      'radius: var(--ds-radius-card) 8px',
      'focus-outline: outline: none',
    ])
  })

  it.each(RULE_NAMES)('adds no new %s literal to any stylesheet', (rule) => {
    const over = Object.entries(current[rule])
      .filter(([file, count]) => count > (baseline.debt[rule][file] ?? 0))
      .map(([file, count]) => ({
        file,
        count,
        allowed: baseline.debt[rule][file] ?? 0,
        offences: debt
          .filter((o) => o.rule === rule && o.file === file)
          .map((o) => `${o.selector} { ${o.value} }`),
      }))
    expect(over, RULES).toEqual([])
  })

  it.each(RULE_NAMES)('lowers the %s baseline once a stylesheet uses the token', (rule) => {
    const fixed = Object.entries(baseline.debt[rule])
      .filter(([file, allowed]) => (current[rule][file] ?? 0) < allowed)
      .map(([file, allowed]) => ({ file, allowed, now: current[rule][file] ?? 0 }))
    expect(fixed, 'Lower these counts in stylesheet-tokens-baseline.json').toEqual([])
  })

  it('keeps only exceptions that still match a rule in a stylesheet', () => {
    const live = new Set(allOffences.map(exceptionKey))
    const stale = baseline.exceptions.filter((exception) => !live.has(exceptionKey(exception)))
    expect(stale, 'Remove these from the exceptions in stylesheet-tokens-baseline.json').toEqual([])
  })

  it('gives every exception a reason', () => {
    expect(baseline.exceptions.filter(({ reason }) => reason.trim().length < 20)).toEqual([])
  })
})
