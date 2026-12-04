import type { Page } from '@playwright/test'

export type LayoutDefectKind = 'ua-link' | 'nested-frame' | 'stacked-padding' | 'heading-gap'

export interface LayoutDefect {
  kind: LayoutDefectKind
  target: string
  detail: string
}

export interface LayoutLimits {
  minFrameWidth: number
  minFrameHeight: number
  maxInset: number
  headingGapRatio: number
}

export const LAYOUT_LIMITS: LayoutLimits = {
  minFrameWidth: 240,
  minFrameHeight: 48,
  maxInset: 40,
  headingGapRatio: 0.4,
}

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

      const clippedAway = (el: Element, container: Element): boolean => {
        for (let node: Element | null = el; node && node !== container; node = node.parentElement) {
          if (getComputedStyle(node).display === 'contents') continue
          const rect = node.getBoundingClientRect()
          if (rect.width <= 1 || rect.height <= 1) return true
        }
        return false
      }

      const contentRects = (container: Element, skip: (owner: Element) => boolean): DOMRect[] => {
        const rects: DOMRect[] = []
        const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT)
        for (let text = walker.nextNode(); text; text = walker.nextNode()) {
          if (!text.textContent?.trim()) continue
          const owner = text.parentElement
          if (!owner || !visible(owner) || skip(owner) || clippedAway(owner, container)) continue
          const range = document.createRange()
          range.selectNodeContents(text)
          for (const rect of range.getClientRects())
            if (rect.width > 0 && rect.height > 0) rects.push(rect)
        }
        // A box painted with a background image (a card cover) is a picture like an <img>.
        const pictures = [...container.querySelectorAll('*')].filter(
          (el) =>
            el.matches(MEDIA) || (getComputedStyle(el).backgroundImage !== 'none' && visible(el)),
        )
        for (const media of pictures) {
          const rect = media.getBoundingClientRect()
          if (rect.width === 0 || rect.height === 0 || skip(media)) continue
          rects.push(rect)
        }
        return rects
      }

      const HEADINGS = 'h1, h2, h3'
      const OUT_OF_FLOW = new Set(['absolute', 'fixed'])
      const FIELDS =
        'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]), textarea, select, [role="textbox"], [role="combobox"], [role="searchbox"]'
      const PICTURES = 'img, svg, iframe, video, canvas'
      const CONTROLS_DRAWN_WHEN_FILLED =
        'button, [role="button"], [role="checkbox"], [role="radio"], [role="switch"], input[type="checkbox"], input[type="radio"]'

      const drawn = (el: Element): boolean => {
        const style = getComputedStyle(el)
        return (
          !/rgba\(.*,\s*0\)$|transparent/.test(style.backgroundColor) ||
          style.boxShadow !== 'none' ||
          ['top', 'right', 'bottom', 'left'].some((side) => sideDrawn(style, side))
        )
      }

      const boxRects = (container: Element): DOMRect[] =>
        [
          container,
          ...container.querySelectorAll(`${FIELDS}, ${PICTURES}, ${CONTROLS_DRAWN_WHEN_FILLED}`),
        ]
          .filter(
            (el) =>
              (el.matches(FIELDS) ||
                el.matches(PICTURES) ||
                (el.matches(CONTROLS_DRAWN_WHEN_FILLED) && drawn(el))) &&
              visible(el) &&
              !clippedAway(el, container),
          )
          .map((el) => el.getBoundingClientRect())
          .filter((r) => r.width > 1 && r.height > 1)

      const textUnder = (
        heading: Element,
        span: { left: number; right: number; bottom: number },
        reach: number,
      ): { block: Element; top: number } | null => {
        for (let anchor: Element = heading; ;) {
          for (let next = anchor.nextElementSibling; next; next = next.nextElementSibling) {
            if (!visible(next) || OUT_OF_FLOW.has(getComputedStyle(next).position)) continue
            const under = [...contentRects(next, () => false), ...boxRects(next)].filter(
              (r) => r.right > span.left && r.left < span.right && r.bottom > span.bottom,
            )
            if (under.length > 0) return { block: next, top: Math.min(...under.map((r) => r.top)) }
          }
          const parent = anchor.parentElement
          if (
            !parent ||
            parent === rootEl ||
            parent.getBoundingClientRect().bottom - span.bottom >= reach
          )
            return null
          anchor = parent
        }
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
        const lines = contentRects(frame, (owner) => insideInnerFrame(owner, frame))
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

      for (const heading of rootEl.querySelectorAll(HEADINGS)) {
        if (!visible(heading)) continue
        const box = heading.getBoundingClientRect()
        if (box.width <= 1 || box.height <= 1) continue
        const lines = contentRects(heading, () => false)
        if (lines.length === 0) continue
        const fontSize = parseFloat(getComputedStyle(heading).fontSize)
        const minGap = Math.max(1, Math.round(fontSize * limits.headingGapRatio))
        const span = {
          left: Math.min(...lines.map((r) => r.left)),
          right: Math.max(...lines.map((r) => r.right)),
          bottom: Math.max(...lines.map((r) => r.bottom)),
        }
        const under = textUnder(heading, span, minGap)
        if (!under) continue
        const gap = Math.round(under.top - span.bottom)
        if (gap < minGap) {
          defects.push({
            kind: 'heading-gap',
            target: describe(heading),
            detail: `"${(heading.textContent ?? '').trim().slice(0, 40)}" (${heading.tagName.toLowerCase()}, ${fontSize}px): the text under it (${describe(under.block)}) starts ${gap}px below its last line (needs at least ${minGap}px)`,
          })
        }
      }

      return defects
    },
    { rootSelector: root, limits },
  ) as Promise<LayoutDefect[]>
}
