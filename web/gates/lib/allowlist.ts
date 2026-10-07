import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import type { AxeResults } from 'axe-core'
import { WEB_DIR } from './manifest'

export const ALLOWLIST_JSON = resolve(WEB_DIR, 'gates', 'a11y-allowlist.json')
export const A11Y_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
export const RECORD = process.env.AGNES_A11Y_RECORD === '1'

export interface AllowEntry {
  id: string
  target: string
  reason: string
}
export interface Allowlist {
  pages: Record<string, AllowEntry[]>
}
export interface ViolationKey {
  id: string
  target: string
  help: string
  impact: string
  /** The offending element's own markup, as axe captured it. See `nodeSignature`. */
  html: string
}

export function loadAllowlist(): Allowlist {
  if (!existsSync(ALLOWLIST_JSON)) return { pages: {} }
  return JSON.parse(readFileSync(ALLOWLIST_JSON, 'utf8')) as Allowlist
}

export function saveAllowlist(list: Allowlist): void {
  const sorted: Allowlist = { pages: {} }
  for (const path of Object.keys(list.pages).sort()) {
    const entries = list.pages[path] ?? []
    if (entries.length === 0) continue
    sorted.pages[path] = [...entries].sort((a, b) => keyOf(a).localeCompare(keyOf(b)))
  }
  writeFileSync(ALLOWLIST_JSON, JSON.stringify(sorted, null, 2) + '\n')
}

export function keyOf(v: { id: string; target: string }): string {
  return `${v.id}::${v.target}`
}

/** One key per (rule, node) so an allowlist entry pins a single element, not a whole rule. */
export function violationKeys(results: AxeResults): ViolationKey[] {
  const keys: ViolationKey[] = []
  for (const v of results.violations) {
    for (const node of v.nodes) {
      const target = node.target
        .map((t) => (Array.isArray(t) ? t.join(' >>> ') : String(t)))
        .join(' ')
      keys.push({
        id: v.id,
        target,
        help: v.help,
        impact: v.impact ?? 'unknown',
        html: node.html,
      })
    }
  }
  return keys.sort((a, b) => keyOf(a).localeCompare(keyOf(b)))
}

/** Violations counted per WCAG rule — the one identity that survives a rewrite. An axe target is a
 *  CSS selector, so a React shell moves every key on the page at once, while the rule and how often
 *  it fires are what the rewrite actually promises to hold. */
export function countByRule(vs: { id: string }[]): Record<string, number> {
  const counts: Record<string, number> = {}
  for (const v of vs) counts[v.id] = (counts[v.id] ?? 0) + 1
  return counts
}

/** True when two finding sets fire the same rules the same number of times, however their nodes are
 *  named. A baseline and a fresh audit that agree here but disagree key by key have been re-keyed,
 *  not regressed. */
export function sameRuleCounts(a: { id: string }[], b: { id: string }[]): boolean {
  const left = countByRule(a)
  const right = countByRule(b)
  const ids = new Set([...Object.keys(left), ...Object.keys(right)])
  return [...ids].every((id) => left[id] === right[id])
}

/** A violation identified by its RULE and the offending element's own markup, whitespace
 *  normalised — what survives being mounted somewhere else.
 *
 *  An axe target is a CSS selector, and the React shell mounts the page inside `#agnes-spa`, so
 *  selectors move wholesale between a page and its `/_legacy` twin while the element carrying the
 *  violation — a button with no accessible name, an input with no label — is the same element
 *  written the same way. That makes this the identity a twin comparison can use where a selector
 *  would report the move and a rule count would miss a swap. */
export function nodeSignature(v: { id: string; html: string }): string {
  return `${v.id}::${v.html
    .replace(/\s+/g, ' ')
    .replace(/\b\d+[smhd] ago\b/g, '# ago')
    .trim()}`
}

export const RECORDED_REASON =
  'baseline: recorded before the gate existed — fix the finding or replace this text with the real reason when touching the page'
