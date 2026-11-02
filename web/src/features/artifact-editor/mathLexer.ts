import { MarkdownManager } from '@tiptap/markdown'
import type { JSONContent } from '@tiptap/core'
import { maskMath } from './math'

interface LexerLike {
  options?: { extensions?: { childTokens?: Record<string, unknown> } | null }
  tokens?: { links?: Record<string, unknown> }
  inlineTokens: (src: string, tokens?: unknown[]) => unknown[]
}

interface TokenizerLike {
  lexer?: LexerLike
  url: (src: string) => unknown
}

interface ManagerLike {
  applyMarkToContent: (markType: string, content: JSONContent[], attrs?: unknown) => JSONContent[]
}

interface Scope {
  nonce: string
  byToken: Map<string, string>
  byRaw: Map<string, string>
  aliased: Set<string>
}

const MARK = '⁂'
const NONCE_LENGTH = 12
const PLACEHOLDER = new RegExp(`${MARK}[a-z0-9]{${NONCE_LENGTH}}\\d+${MARK}`)
const PLACEHOLDER_HERE = new RegExp(`^${PLACEHOLDER.source}`)

const scopes = new WeakMap<object, Scope>()
let current: LexerLike | null = null
let depth = 0
let installed = false

function newNonce(): string {
  let nonce = ''
  while (nonce.length < NONCE_LENGTH) nonce += Math.random().toString(36).slice(2)
  return nonce.slice(0, NONCE_LENGTH)
}

function scopeOf(lexer: LexerLike): Scope {
  let scope = scopes.get(lexer)
  if (!scope) {
    scope = { nonce: newNonce(), byToken: new Map(), byRaw: new Map(), aliased: new Set() }
    scopes.set(lexer, scope)
  }
  return scope
}

function tokenFor(scope: Scope, raw: string): string {
  const known = scope.byRaw.get(raw)
  if (known) return known
  const token = `${MARK}${scope.nonce}${scope.byToken.size}${MARK}`
  scope.byToken.set(token, raw)
  scope.byRaw.set(raw, token)
  return token
}

function activeScope(lexer: LexerLike | null): Scope | null {
  return lexer ? (scopes.get(lexer) ?? null) : null
}

export function placeholderAt(src: string): { length: number; raw: string } | null {
  const scope = activeScope(current)
  if (!scope) return null
  const found = PLACEHOLDER_HERE.exec(src)
  if (!found) return null
  const raw = scope.byToken.get(found[0])
  return raw === undefined ? null : { length: found[0].length, raw }
}

function firstPlaceholder(src: string, scope: Scope): number {
  let from = 0
  while (from < src.length) {
    const at = src.indexOf(MARK, from)
    if (at < 0) return -1
    const found = PLACEHOLDER_HERE.exec(src.slice(at))
    if (found && scope.byToken.has(found[0])) return at
    from = at + 1
  }
  return -1
}

export function nextPlaceholderIndex(src: string): number {
  const scope = activeScope(current)
  return scope ? firstPlaceholder(src, scope) : -1
}

function aliasReferenceLabels(lexer: LexerLike, scope: Scope): void {
  const links = lexer.tokens?.links
  if (!links) return
  for (const key of Object.keys(links)) {
    if (scope.aliased.has(key)) continue
    scope.aliased.add(key)
    const masked = maskMath(key, (raw) => tokenFor(scope, raw))
    if (masked !== null && masked !== key) links[masked] = links[key]
  }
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
    while (src.includes(scope.nonce)) scope.nonce = newNonce()
    aliasReferenceLabels(this, scope)
    const masked = maskMath(src, (raw) => tokenFor(scope, raw))
    const previous = current
    current = this
    depth += 1
    try {
      return inlineTokens.call(this, masked ?? src, tokens)
    } finally {
      depth -= 1
      current = previous
    }
  }

  const tokenizer = marked.Tokenizer.prototype
  const url = tokenizer.url
  tokenizer.url = function (this: TokenizerLike, src: string) {
    const scope = activeScope(this.lexer ?? current)
    const cut = scope ? firstPlaceholder(src, scope) : -1
    if (cut < 0) return url.call(this, src)
    return cut === 0 ? undefined : url.call(this, src.slice(0, cut))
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
