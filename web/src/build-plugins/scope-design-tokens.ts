import type { Plugin as PostcssPlugin, Rule } from 'postcss'

/* The compiled design system declares its tokens on `:root`, which is the whole
   document — not just the part React owns. Thirteen of those names are spelled
   the same as tokens the legacy stylesheets already declare there, and the two
   families disagree on format: the design system writes colors as bare channels
   (`--border: 229 231 235`, for `rgb(var(--border))`) where the legacy sheets
   write a color (`--border: var(--ds-border)`). The SPA bundle loads last, so on
   an SPA page every legacy rule reading one of those names substitutes a value
   that is not a color — `border: 1px solid 229 231 235` — which is invalid at
   computed-value time and therefore dropped wholesale. That is why the filter
   input on the digests page lost its border while its markup stayed identical:
   nothing overrode the rule, the rule stopped existing. Radius and shadow names
   collide too, and those stay valid, so they change the look quietly instead.

   The tokens belong to the subtree the design system renders, so scope them to
   it. `#agnes-spa` is the mount point; `.tailwindcss-preflight` is the Radix
   portal div, which lives outside the mount and needs the same tokens. `:host`
   is left alone — it addresses a shadow root, never the legacy document. */
export const SCOPE =
  "#agnes-spa, .tailwindcss-preflight, body > [role=toolbar], [class~='tw:z-overlay']"

const DESIGN_PACKAGE = '@keboola/design'

/** Replaces a `:root` part of a selector list with the SPA's own scope. */
export function scopeRootSelector(selector: string): string {
  return selector
    .split(',')
    .map((part) => (part.trim() === ':root' ? SCOPE : part.trim()))
    .join(', ')
}

/**
 * Moves the design system's tokens off `:root` and onto the SPA subtree. Runs
 * over the flattened stylesheet, so it is scoped by each rule's own source file
 * rather than by the module the `@import` sits in.
 */
export function scopeDesignTokensPostcss(): PostcssPlugin {
  return {
    postcssPlugin: 'agnes-scope-design-tokens',
    Rule(rule: Rule) {
      if (!rule.selector.includes(':root')) return
      if (!(rule.source?.input?.file ?? '').includes(DESIGN_PACKAGE)) return
      rule.selector = scopeRootSelector(rule.selector)
    },
  }
}
scopeDesignTokensPostcss.postcss = true
