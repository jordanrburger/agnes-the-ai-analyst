import type { Plugin } from 'vite'

const LEAVE = /(?:window\.)?location\.(?:assign|replace)\(/g
const RELOAD = /(?:window\.)?location\.reload\(/g
const HREF_ASSIGNMENT = /(?:window\.)?location\.href\s*=(?!=)\s*([^\n;]+)/g
const BODY = /(?<![.\w$])(?:window\.)?document\.body\b(?!\s*=[^=])/g
const SCROLL = /(?<![.\w$])window\.scroll(?:To)?\(/g
const PAGE_TOP = /([\w$]+(?:\.[\w$]+)*)\.getBoundingClientRect\(\)\.top\s*\+\s*window\.scrollY/g
const VIEWPORT_HEIGHT = /(?<![-\w.$])(\d*\.?\d+)[dsl]?vh\b/g
const PAGE_SCROLL_Y = /(?<![.\w$])window\.(?:scrollY|pageYOffset)\b(?!\s*=[^=])/g
const TOAST_SHOW = /\bfunction show\(/
const TOAST_MODULE = '/web/src/patterns/toast.tsx'
const HELD_SHOW = `
function show(text: string, kind: ToastKind = '', options: ToastOptions = {}): Dismiss {
  if (kind === 'error' && typeof window !== 'undefined' && window.agnesPrototypeIsSimulated?.(text)) return () => {}
  const undo = options.action && /undo/i.test(options.action.label) ? options.action.onClick : null
  const hold = (kind === 'success' || undo) && typeof window !== 'undefined' ? window.agnesPrototypeSuccess : undefined
  return hold ? hold(text, () => shownNow(text, kind, options), undo) : shownNow(text, kind, options)
}
`

export const rewriteLocation = (code: string) =>
  code
    .replace(LEAVE, 'window.agnesPrototypeLeave(')
    .replace(RELOAD, 'window.agnesPrototypeReload(')
    .replace(HREF_ASSIGNMENT, 'window.agnesPrototypeLeave($1)')

export const rewriteStage = (code: string) =>
  code
    .replace(BODY, 'window.agnesPrototypeBody()')
    .replace(SCROLL, 'window.agnesPrototypeScrollTo(')
    .replace(PAGE_TOP, 'window.agnesPrototypeTop($1)')
    .replace(PAGE_SCROLL_Y, 'window.agnesPrototypeScrollY()')
    .replace(VIEWPORT_HEIGHT, 'calc(var(--pa-vh, 1vh) * $1)')

const holdSuccessToasts = (code: string) =>
  TOAST_SHOW.test(code) ? code.replace(TOAST_SHOW, 'function shownNow(') + HELD_SHOW : code

const SCRIPT = /\.[cm]?[jt]sx?(?:\?|$)/
const CHAT_COPY_MODULE = '/web/src/features/chat/errorCopy.ts'
const UNDELIVERED = /\bundeliveredSubmit: `/
const DELIVERY_MODULE = /\/node_modules\/@keboola\/design\/dist\/AIKit-[^/]+\.js/
const FAILED_TO_SEND = /children: \["Failed to send",/

const simulatedWords = (code: string, id: string) => {
  if (id.endsWith(CHAT_COPY_MODULE))
    return code.replace(
      UNDELIVERED,
      "undeliveredSubmit: window.agnesPrototypeWord?.('chat.undelivered') ?? `",
    )
  if (DELIVERY_MODULE.test(id))
    return code.replace(
      FAILED_TO_SEND,
      'children: [window.agnesPrototypeWord?.("chat.not-sent") ?? "Failed to send",',
    )
  return code
}

export const leaveInPlace = (): Plugin => ({
  name: 'agnes-prototype-leave-in-place',
  enforce: 'pre',
  transform(code, id) {
    if (id.includes('/prototype-artifact/') || !SCRIPT.test(id)) return null
    const ownCode = id.includes('/web/src/') && !id.includes('/node_modules/')
    const router = /\/node_modules\/@tanstack\/(?:router-core|react-router)\//.test(id)
    const staged = rewriteStage(code)
    const moved = ownCode || router ? rewriteLocation(staged) : staged
    const worded = simulatedWords(moved, id)
    const next = id.endsWith(TOAST_MODULE) ? holdSuccessToasts(worded) : worded
    return next === code ? null : { code: next, map: null }
  },
})
