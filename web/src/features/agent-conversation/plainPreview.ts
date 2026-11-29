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
          : token.type === 'checkbox'
            ? token.checked
              ? '[x] '
              : '[ ] '
            : token.type === 'html'
              ? token.raw
              : 'tokens' in token && token.tokens
                ? textOf(token.tokens)
                : 'text' in token && typeof token.text === 'string'
                  ? token.text
                  : ''
      return BLOCKS.has(token.type) ? ` ${inner} ` : inner
    })
    .join('')
}

export const plainPreview = (markdown: string): string =>
  textOf(new Lexer().lex(markdown)).replace(/\s+/g, ' ').trim()
