import { MarkdownManager } from '@tiptap/markdown'
import type { JSONContent } from '@tiptap/core'
import { maskMath, pickNonce } from './math'

interface LexerLike {
  blockTokens: (src: string, tokens?: unknown[]) => unknown[]
  options?: {
    extensions?: { childTokens?: Record<string, unknown>; block?: BlockTokenizer[] } | null
  }
  tokens?: unknown
  inlineTokens: (src: string, tokens?: unknown[]) => unknown[]
  inline: (src: string, tokens?: unknown[]) => unknown[]
  inlineQueue?: { src: string; tokens: unknown[] }[]
}

const ORDERED_WRAPPED = Symbol('orderedWrapped')

type BlockTokenizer = ((this: { lexer?: LexerLike }, src: string, tokens: unknown[]) => unknown) & {
  [ORDERED_WRAPPED]?: true
}

interface TokenizerLike {
  lexer?: LexerLike
  url: (src: string) => unknown
  reflink: (src: string, links: Record<string, unknown>) => unknown
}

interface ManagerLike {
  applyMarkToContent: (markType: string, content: JSONContent[], attrs?: unknown) => JSONContent[]
}

interface Scope {
  nonce: string | null
  byToken: Map<string, string>
  byRaw: Map<string, string>
}

const MARK = '⁂'
const LIST_START = /^ {0,3}(?:[-*+]|\d{1,9}[.)])[ \t]/
const ORDERED_LINE = /^[ \t]*\d{1,9}[.)][ \t]/

function listHasOrdered(src: string): boolean {
  const lines = src.split('\n')
  if (!LIST_START.test(lines[0] ?? '')) return false
  for (const line of lines) {
    if (line.trim() === '') continue
    if (ORDERED_LINE.test(line)) return true
    if (!/^\s/.test(line) && !LIST_START.test(line)) return false
  }
  return false
}

const scopes = new WeakMap<object, Scope>()
let current: LexerLike | null = null
const orderedUnits = new WeakSet<object>()
let orderedDepth = 0
let depth = 0
let installed = false

function asCurrent<T>(lexer: LexerLike, run: () => T): T {
  const previous = current
  current = lexer
  depth += 1
  try {
    return run()
  } finally {
    depth -= 1
    current = previous
  }
}

function scopeOf(lexer: LexerLike): Scope {
  let scope = scopes.get(lexer)
  if (!scope) {
    scope = { nonce: null, byToken: new Map(), byRaw: new Map() }
    scopes.set(lexer, scope)
  }
  return scope
}

function nonceOf(lexer: LexerLike, scope: Scope): string {
  if (scope.nonce === null) scope.nonce = pickNonce(JSON.stringify(lexer.tokens ?? []))
  return scope.nonce
}

function tokenFor(scope: Scope, nonce: string, raw: string): string {
  const known = scope.byRaw.get(raw)
  if (known) return known
  const token = `${MARK}${nonce}${scope.byToken.size}${MARK}`
  scope.byToken.set(token, raw)
  scope.byRaw.set(raw, token)
  return token
}

function activeScope(lexer: LexerLike | null): Scope | null {
  return lexer ? (scopes.get(lexer) ?? null) : null
}

function placeholderRegex(nonce: string): RegExp {
  return new RegExp(`${MARK}${nonce}\\d+${MARK}`, 'g')
}

export function placeholderAt(src: string): { length: number; raw: string } | null {
  const scope = activeScope(current)
  if (!scope?.nonce) return null
  const prefix = `${MARK}${scope.nonce}`
  if (!src.startsWith(prefix)) return null
  const digits = /^\d+/.exec(src.slice(prefix.length))
  if (!digits) return null
  const end = prefix.length + digits[0].length
  if (src[end] !== MARK) return null
  const raw = scope.byToken.get(src.slice(0, end + 1))
  return raw === undefined ? null : { length: end + 1, raw }
}

export function nextPlaceholderIndex(src: string): number {
  const scope = activeScope(current)
  if (!scope?.nonce) return -1
  const prefix = `${MARK}${scope.nonce}`
  let from = 0
  while (from < src.length) {
    const at = src.indexOf(prefix, from)
    if (at < 0) return -1
    if (placeholderAt(src.slice(at))) return at
    from = at + 1
  }
  return -1
}

function unmask(text: string, scope: Scope): string {
  if (!scope.nonce) return text
  return text.replace(
    placeholderRegex(scope.nonce),
    (token) => scope.byToken.get(token)?.toLowerCase() ?? token,
  )
}

export function declinesDisplayInList(raw: string): boolean {
  return orderedDepth > 0 && raw.includes('\n')
}

export function installMathLexing(): void {
  if (installed) return
  installed = true
  const probe = new MarkdownManager({ extensions: [] })
  const marked = probe.instance as unknown as {
    Lexer: { prototype: LexerLike }
    Tokenizer: { prototype: TokenizerLike }
  }
  const lexer = marked.Lexer.prototype
  const inlineTokens = lexer.inlineTokens
  lexer.inlineTokens = function (this: LexerLike, src: string, tokens?: unknown[]) {
    if (depth > 0 || !this.options?.extensions?.childTokens?.mathInline) {
      return inlineTokens.call(this, src, tokens)
    }
    const scope = scopeOf(this)
    const nonce = nonceOf(this, scope)
    const masked = maskMath(
      src,
      (raw) => tokenFor(scope, nonce, raw),
      (span, raw) =>
        span.display && raw.includes('\n') && tokens !== undefined && orderedUnits.has(tokens),
    )
    return asCurrent(this, () => inlineTokens.call(this, masked ?? src, tokens))
  }

  const blockTokens = lexer.blockTokens
  lexer.blockTokens = function (this: LexerLike, src: string, tokens?: unknown[]) {
    const blocks = this.options?.extensions?.block
    if (blocks) {
      blocks.forEach((tokenize, index) => {
        if (tokenize[ORDERED_WRAPPED]) return
        const wrapped: BlockTokenizer = function (this, text, found) {
          if (!listHasOrdered(text)) return tokenize.call(this, text, found)
          orderedDepth += 1
          try {
            return tokenize.call(this, text, found)
          } finally {
            orderedDepth -= 1
          }
        }
        wrapped[ORDERED_WRAPPED] = true
        blocks[index] = wrapped
      })
    }
    return blockTokens.call(this, src, tokens)
  }

  const inline = lexer.inline
  lexer.inline = function (this: LexerLike, src: string, tokens?: unknown[]) {
    const before = this.inlineQueue?.length ?? 0
    const result = inline.call(this, src, tokens)
    if (orderedDepth > 0) {
      for (const entry of this.inlineQueue?.slice(before) ?? []) orderedUnits.add(entry.tokens)
    }
    return result
  }

  const tokenizer = marked.Tokenizer.prototype
  const url = tokenizer.url
  tokenizer.url = function (this: TokenizerLike, src: string) {
    const lexerOfUrl = this.lexer ?? current
    const scope = activeScope(lexerOfUrl)
    const cut = scope?.nonce ? src.indexOf(`${MARK}${scope.nonce}`) : -1
    if (cut < 0) return url.call(this, src)
    return cut === 0 ? undefined : url.call(this, src.slice(0, cut))
  }

  const reflink = tokenizer.reflink
  tokenizer.reflink = function (this: TokenizerLike, src: string, links: Record<string, unknown>) {
    const scope = activeScope(this.lexer ?? current)
    if (!scope?.nonce) return reflink.call(this, src, links)
    const folded = new Proxy(links, {
      get: (target, prop) =>
        typeof prop === 'string' ? (target[unmask(prop, scope)] ?? target[prop]) : undefined,
    })
    return reflink.call(this, src, folded)
  }

  const manager = MarkdownManager.prototype as unknown as ManagerLike
  const applyMark = manager.applyMarkToContent
  manager.applyMarkToContent = function (
    this: ManagerLike,
    markType: string,
    content: JSONContent[],
    attrs?: unknown,
  ) {
    return content.flatMap((node) => {
      if (node.type !== 'mathInline') return applyMark.call(this, markType, [node], attrs)
      const mark = attrs ? { type: markType, attrs } : { type: markType }
      return [{ ...node, marks: [...(node.marks ?? []), mark] } as JSONContent]
    })
  }
}
