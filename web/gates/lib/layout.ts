import type { Page } from '@playwright/test'

export type LayoutDefectKind = 'ua-link' | 'nested-frame' | 'stacked-padding'

export interface LayoutDefect {
  kind: LayoutDefectKind
  target: string
  detail: string
}

export interface LayoutLimits {
  minFrameWidth: number
  minFrameHeight: number
  maxInset: number
}

export const LAYOUT_LIMITS: LayoutLimits = { minFrameWidth: 240, minFrameHeight: 48, maxInset: 40 }

export async function findLayoutDefects(
  page: Page,
  root = '#agnes-spa',
  limits: LayoutLimits = LAYOUT_LIMITS,
): Promise<LayoutDefect[]> {
  return page.evaluate(
    ({ rootSelector, limits }) => {
      const rootEl = document.querySelector(rootSelector)
      if (!rootEl) return []
      const defects: { kind: string; target: string; detail: string }[] = []
      const UA_LINK_COLORS = new Set(['rgb(0, 0, 238)', 'rgb(85, 26, 139)'])
      const UNFRAMED = 'pre, code'
      const CONTROLS = new Set(['INPUT', 'TEXTAREA', 'SELECT', 'BUTTON', 'IMG', 'IFRAME', 'svg'])
      const EDITORS = '.cm-editor'

      const describe = (el: Element): string => {
        const parts: string[] = []
        let node: Element | null = el
        while (node && node !== rootEl && parts.length < 3) {
          const cls = [...node.classList].filter((c) => !c.includes(':')).slice(0, 2)
          const tag = node.tagName.toLowerCase()
          parts.unshift(
            node.id ? `${tag}#${node.id}` : cls.length ? `${tag}.${cls.join('.')}` : tag,
          )
          node = node.parentElement
        }
        return parts.join(' > ')
      }

      const visible = (el: Element): boolean => {
        const rect = el.getBoundingClientRect()
        if (rect.width === 0 || rect.height === 0) return false
        const style = getComputedStyle(el)
        return (
          style.visibility !== 'hidden' && style.display !== 'none' && Number(style.opacity) > 0
        )
      }

      const sideDrawn = (style: CSSStyleDeclaration, side: string): boolean =>
        parseFloat(style.getPropertyValue(`border-${side}-width`)) > 0 &&
        style.getPropertyValue(`border-${side}-style`) !== 'none' &&
        !/rgba\(.*,\s*0\)$|transparent/.test(style.getPropertyValue(`border-${side}-color`))

      const textOutsideControls = (el: Element): string =>
        [...el.querySelectorAll('textarea')].reduce(
          (text, control) => text.replace(control.textContent ?? '', ''),
          el.textContent ?? '',
        )

      const isFrame = (el: Element): boolean => {
        if (CONTROLS.has(el.tagName) || el.matches(EDITORS)) return false
        const rect = el.getBoundingClientRect()
        if (rect.width < limits.minFrameWidth || rect.height < limits.minFrameHeight) return false
        const style = getComputedStyle(el)
        if (!['top', 'right', 'bottom', 'left'].every((side) => sideDrawn(style, side)))
          return false
        if (!visible(el) || el.matches(UNFRAMED)) return false
        return textOutsideControls(el).trim() !== ''
      }

      for (const link of rootEl.querySelectorAll('a[href]')) {
        if (!visible(link)) continue
        const color = getComputedStyle(link).color
        if (UA_LINK_COLORS.has(color)) {
          defects.push({
            kind: 'ua-link',
            target: describe(link),
            detail: `"${(link.textContent ?? '').trim().slice(0, 40)}" renders in the browser default ${color}`,
          })
        }
      }

      const frames = [...rootEl.querySelectorAll('*')].filter(isFrame)
      const frameSet = new Set(frames)
      const MEDIA = 'img, iframe, video, canvas'

      const insideInnerFrame = (el: Element, frame: Element): boolean => {
        for (let inner: Element | null = el; inner && inner !== frame; inner = inner.parentElement)
          if (frameSet.has(inner)) return true
        return false
      }

      for (const frame of frames) {
        let ancestor = frame.parentElement
        while (ancestor && ancestor !== rootEl && !frameSet.has(ancestor))
          ancestor = ancestor.parentElement
        if (ancestor && ancestor !== rootEl && frameSet.has(ancestor)) {
          defects.push({
            kind: 'nested-frame',
            target: describe(frame),
            detail: `a bordered box drawn inside another bordered box (${describe(ancestor)})`,
          })
        }
      }

      for (const frame of frames) {
        if (frame.tagName === 'TABLE') continue
        const style = getComputedStyle(frame)
        const box = frame.getBoundingClientRect()
        const innerTop = box.top + parseFloat(style.borderTopWidth)
        const innerLeft = box.left + parseFloat(style.borderLeftWidth)
        const walker = document.createTreeWalker(frame, NodeFilter.SHOW_TEXT)
        const lines: DOMRect[] = []
        for (let text = walker.nextNode(); text; text = walker.nextNode()) {
          if (!text.textContent?.trim()) continue
          const owner = text.parentElement
          if (!owner || !visible(owner) || insideInnerFrame(owner, frame)) continue
          const range = document.createRange()
          range.selectNodeContents(text)
          for (const rect of range.getClientRects()) if (rect.width > 0) lines.push(rect)
        }
        for (const media of frame.querySelectorAll(MEDIA)) {
          const rect = media.getBoundingClientRect()
          if (rect.width === 0 || rect.height === 0 || insideInnerFrame(media, frame)) continue
          lines.push(rect)
        }
        lines.sort((a, b) => a.top - b.top || a.left - b.left)
        const first = lines[0]
        if (!first) continue
        const top = first.top
        const left = Math.min(
          ...lines.filter((r) => r.top < first.bottom && r.bottom > first.top).map((r) => r.left),
        )
        const insetTop = Math.round(top - innerTop)
        const insetLeft = Math.round(left - innerLeft)
        if (insetTop > limits.maxInset || insetLeft > limits.maxInset) {
          defects.push({
            kind: 'stacked-padding',
            target: describe(frame),
            detail: `first text sits ${insetTop}px from the top and ${insetLeft}px from the left edge (limit ${limits.maxInset}px)`,
          })
        }
      }

      return defects
    },
    { rootSelector: root, limits },
  ) as Promise<LayoutDefect[]>
}
