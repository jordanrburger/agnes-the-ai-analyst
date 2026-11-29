import { Lexer, type Token } from 'marked'

const BLOCKS: ReadonlySet<string> = new Set([
  'paragraph',
  'heading',
  'blockquote',
  'list_item',
  'code',
  'space',
  'hr',
  'br',
])

function textOf(tokens: readonly Token[]): string {
  return tokens
    .map((token) => {
      const inner =
        token.type === 'list'
          ? (token.items as Token[]).map((item) => textOf([item])).join(' ')
          : token.type === 'html'
            ? ''
            : 'tokens' in token && token.tokens
              ? textOf(token.tokens)
              : 'text' in token && typeof token.text === 'string'
                ? token.text
                : ''
      return BLOCKS.has(token.type) ? ` ${inner} ` : inner
    })
    .join('')
}

const CLOSERS = ['**', '__', '*', '_', '~~', '`']

const plainOf = (markdown: string): string =>
  textOf(new Lexer().lex(markdown)).replace(/\s+/g, ' ').trim()

export const plainPreview = (markdown: string): string => {
  const plain = plainOf(markdown)
  if (!markdown.trimEnd().endsWith('…')) return plain
  return CLOSERS.map((closer) => plainOf(markdown.trimEnd() + closer)).reduce(
    (best, candidate) => (candidate.length < best.length ? candidate : best),
    plain,
  )
}
