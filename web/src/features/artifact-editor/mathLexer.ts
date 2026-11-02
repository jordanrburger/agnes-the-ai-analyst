import { MarkdownManager } from '@tiptap/markdown'
import type { JSONContent } from '@tiptap/core'
import { SENTINELS, maskMath } from './math'

interface LexerLike {
  options?: { extensions?: { childTokens?: Record<string, unknown> } | null }
  inlineTokens: (src: string, tokens?: unknown[]) => unknown[]
}

interface ManagerLike {
  applyMarkToContent: (markType: string, content: JSONContent[], attrs?: unknown) => JSONContent[]
}

const REGISTRY_LIMIT = 200000
const PLACEHOLDER = new RegExp(`^([${SENTINELS.join('')}])(\\d+)\\1`)

let registry: string[] = []
let depth = 0
let installed = false

export function placeholderAt(src: string): { length: number; raw: string } | null {
  const found = PLACEHOLDER.exec(src)
  if (!found) return null
  const raw = registry[Number(found[2])]
  return raw === undefined ? null : { length: found[0].length, raw }
}

export function nextPlaceholderIndex(src: string): number {
  for (let at = 0; at < src.length; at += 1) {
    if (SENTINELS.includes(src[at] ?? '') && placeholderAt(src.slice(at))) return at
  }
  return -1
}

export function installMathLexing(): void {
  if (installed) return
  installed = true
  const probe = new MarkdownManager({ extensions: [] })
  const lexer = (probe.instance as unknown as { Lexer: { prototype: LexerLike } }).Lexer.prototype
  const inlineTokens = lexer.inlineTokens
  lexer.inlineTokens = function (this: LexerLike, src: string, tokens?: unknown[]) {
    if (depth > 0 || !this.options?.extensions?.childTokens?.mathInline) {
      return inlineTokens.call(this, src, tokens)
    }
    if (registry.length > REGISTRY_LIMIT) registry = []
    const masked = maskMath(src, (raw) => registry.push(raw) - 1)
    depth += 1
    try {
      return inlineTokens.call(this, masked ?? src, tokens)
    } finally {
      depth -= 1
    }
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
