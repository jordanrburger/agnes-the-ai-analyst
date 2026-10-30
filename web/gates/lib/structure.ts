import type { Page } from '@playwright/test'

/** Both shells put the page body into the same chrome:
 *  `app/web/templates/base_admin.html` wraps `{% block admin_content %}` in `<div class="admin-main">`,
 *  and both the SPA shell (`spa_shell_admin.html`) and every Jinja admin page extend that base and fill
 *  `admin_content` — so `.admin-main` is the one wrapper both twins share, excluding the rail, nav and
 *  footer that live outside it. */
export const CONTENT_ROOT = '.admin-main'

export const APP_CONTENT_ROOT = '.container, main.idx'

export const BARE_CONTENT_ROOT = 'main'

export function contentRootFor(chrome: 'admin' | 'app' | 'bare'): string {
  if (chrome === 'bare') return BARE_CONTENT_ROOT
  return chrome === 'app' ? APP_CONTENT_ROOT : CONTENT_ROOT
}

/** `field` is a visible form control (a search box, a select): losing one takes a capability away
 *  just as surely as losing a button, and neither the records nor the link/button inventory see it. */
export interface Action {
  role: 'link' | 'button' | 'field'
  name: string
  href?: string
  /** A field's control kind: the input's `type` (`search`, `checkbox`, …), `select` or `textarea`.
   *  Without it a search box swapped for a checkbox of the same name would pass as the same field. */
  kind?: string
  /** Disabled natively or via `aria-disabled="true"`: present but unusable is not parity. */
  disabled?: boolean
}

export interface Structure {
  records: string[]
  actions: Action[]
}

/** Extract the page body's text records and action inventory, with `masks` and the manifest's
 *  `globalMasks` removed first — the same live regions the pixel gate hides, dropped here rather
 *  than merely hidden, since `innerText` still reads a `visibility:hidden` node. */
export async function extractStructure(
  page: Page,
  rootSelector: string,
  masks: string[],
): Promise<Structure> {
  return page.evaluate(
    ({ rootSelector, masks }) => {
      const root = document.querySelector(rootSelector) as HTMLElement | null
      if (!root) throw new Error(`no element matches ${rootSelector}`)

      // `innerText` on a DETACHED clone is not "rendered" per spec, so it falls back to
      // textContent-like behaviour — script/style contents and all, and none of the
      // block-level newlines a connected node gets. Masking therefore hides elements
      // in the LIVE, connected root (restored immediately after) rather than removing
      // them from a clone, so innerText keeps reading real layout throughout.
      const maskSelector = [...masks, '[aria-hidden="true"]'].join(',')
      const masked = maskSelector ? Array.from(root.querySelectorAll(maskSelector)) : []
      const previousDisplay = masked.map((el) => (el as HTMLElement).style.display)
      masked.forEach((el) => {
        ;(el as HTMLElement).style.display = 'none'
      })

      const records = (root.innerText ?? '')
        .split('\n')
        .map((line) => line.replace(/\s+/g, ' ').trim())
        .filter((line) => line.length > 0)

      masked.forEach((el, i) => {
        ;(el as HTMLElement).style.display = previousDisplay[i] ?? ''
      })

      // An element's own computed `display` says nothing about its ancestors: a link inside a
      // `hidden` strip keeps `display: inline-block` while nothing of it renders. Ask the layout
      // instead, which walks the ancestors (`display: none` anywhere up the tree) and honours
      // `visibility`, the same way `innerText` does for the records.
      const isVisible = (el: Element): boolean => el.checkVisibility({ visibilityProperty: true })

      const isMasked = (el: Element): boolean =>
        maskSelector ? el.closest(maskSelector) !== null : false

      const FIELD_SELECTOR =
        'input:not([type="hidden"]):not([type="submit"]):not([type="button"]), select, textarea'
      const isField = (el: Element): boolean => el.matches(FIELD_SELECTOR)

      const HIDDEN_FROM_NAME = '[aria-hidden="true"]'
      const spokenText = (el: Element): string => {
        const copy = el.cloneNode(true) as HTMLElement
        copy.querySelectorAll(HIDDEN_FROM_NAME).forEach((c) => c.remove())
        return copy.textContent ?? ''
      }

      const nameOf = (el: Element): string => {
        const ariaLabel = el.getAttribute('aria-label')
        if (ariaLabel) return ariaLabel.trim()
        const labelledBy = el.getAttribute('aria-labelledby')
        if (labelledBy) {
          const text = labelledBy
            .split(/\s+/)
            .map((id) => {
              const target = document.getElementById(id)
              return target ? spokenText(target) : ''
            })
            .join(' ')
            .replace(/\s+/g, ' ')
            .trim()
          if (text) return text
        }
        // A form control's own text is its value or options, never its name: it is named by its
        // `<label>`, else its placeholder, the way a reader identifies it.
        if (isField(el)) {
          // A `<label>` that wraps its control also holds the control's own text (a select's
          // options), so the same field would be named "Kind" by `for=` and "Kind AllLocal" when
          // wrapped. Only the label's own text names it.
          const labelText = (label: HTMLLabelElement): string => {
            const copy = label.cloneNode(true) as HTMLElement
            copy
              .querySelectorAll(`input, select, textarea, button, ${HIDDEN_FROM_NAME}`)
              .forEach((c) => c.remove())
            return copy.textContent ?? ''
          }
          const label = Array.from((el as HTMLInputElement).labels ?? [])
            .map(labelText)
            .join(' ')
            .replace(/\s+/g, ' ')
            .trim()
          if (label) return label
          const placeholder = (el.getAttribute('placeholder') ?? '').trim()
          if (placeholder) return placeholder
        } else {
          const text = spokenText(el).replace(/\s+/g, ' ').trim()
          if (text) return text
        }
        return (el.getAttribute('title') ?? '').trim()
      }

      const hrefOf = (el: Element): string | undefined => {
        const href = el.getAttribute('href')
        if (href === null) return undefined
        try {
          // Same-origin targets lose only the origin, which differs between the twins' hosts
          // never; the fragment stays (it picks the section a link opens), and a link off the
          // instance keeps its whole URL, so `/docs` and `https://example.com/docs` differ.
          const url = new URL(href, window.location.href)
          return url.origin === window.location.origin
            ? url.pathname.replace(/^\/_legacy(?=\/)/, '') + url.search + url.hash
            : url.href
        } catch {
          return href
        }
      }

      const actions: Action[] = []
      const candidates = root.querySelectorAll(
        `a[href], button, [role="button"], input[type="submit"], input[type="button"], ${FIELD_SELECTOR}`,
      )
      candidates.forEach((el) => {
        if (isMasked(el) || !isVisible(el)) return
        const ariaCheckbox = el.getAttribute('role') === 'checkbox'
        const role = el.tagName === 'A' ? 'link' : isField(el) || ariaCheckbox ? 'field' : 'button'
        const action: Action = { role, name: nameOf(el) }
        if (role === 'link') action.href = hrefOf(el)
        if (ariaCheckbox) {
          action.kind = 'checkbox'
        } else if (role === 'field') {
          // `.type` normalises a missing or unknown type to `text`, as the browser does.
          action.kind = el instanceof HTMLInputElement ? el.type : el.tagName.toLowerCase()
        }
        if (el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true') {
          action.disabled = true
        }
        actions.push(action)
      })

      return { records, actions }
    },
    { rootSelector, masks },
  )
}

function actionKey(a: Action): string {
  return [a.role, a.kind ?? '', a.name, a.href ?? '', a.disabled ? 'disabled' : ''].join('\u0000')
}

function describeAction(a: Action): string {
  const kind = a.kind ? `[${a.kind}]` : ''
  const href = a.href ? ` → ${a.href}` : ''
  return `${a.role}${kind} "${a.name}"${href}${a.disabled ? ' (disabled)' : ''}`
}

function multisetDiff<T>(a: T[], b: T[], keyOf: (v: T) => string): T[] {
  const counts = new Map<string, number>()
  for (const item of b) counts.set(keyOf(item), (counts.get(keyOf(item)) ?? 0) + 1)
  const missing: T[] = []
  for (const item of a) {
    const key = keyOf(item)
    const count = counts.get(key) ?? 0
    if (count > 0) {
      counts.set(key, count - 1)
    } else {
      missing.push(item)
    }
  }
  return missing
}

/** Compare two structures as sorted multisets (order-insensitive, multiplicity-sensitive) and
 *  report one finding per surplus element on either side — empty when equal. */
export function diffStructure(react: Structure, legacy: Structure): string[] {
  const findings: string[] = []

  for (const record of multisetDiff(legacy.records, react.records, (r) => r)) {
    findings.push(`record missing in React: "${record}"`)
  }
  for (const record of multisetDiff(react.records, legacy.records, (r) => r)) {
    findings.push(`record extra in React: "${record}"`)
  }

  for (const action of multisetDiff(legacy.actions, react.actions, actionKey)) {
    findings.push(`action missing in React: ${describeAction(action)}`)
  }
  for (const action of multisetDiff(react.actions, legacy.actions, actionKey)) {
    findings.push(`action extra in React: ${describeAction(action)}`)
  }

  return findings
}
