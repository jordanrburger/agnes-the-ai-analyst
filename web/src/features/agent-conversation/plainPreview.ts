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

const CLOSERS = ['**', '__', '*', '_', '~~', '`']
const WORD = /[\p{L}\p{N}]/u
const PATH = '/\\.-*_~`'

const plainOf = (markdown: string): string =>
  textOf(new Lexer().lex(markdown)).replace(/\s+/g, ' ').trim()

const opensWord = (markdown: string, marker: string): boolean => {
  for (let at = markdown.indexOf(marker); at >= 0; at = markdown.indexOf(marker, at + 1)) {
    const before = at === 0 ? ' ' : markdown.charAt(at - 1)
    const after = markdown.charAt(at + marker.length)
    const prose = !WORD.test(before) && !PATH.includes(before)
    if (prose && after.trim() !== '' && after !== marker[0]) return true
  }
  return false
}

export const plainPreview = (markdown: string): string => {
  const plain = plainOf(markdown)
  const cut = markdown.trimEnd()
  if (!cut.endsWith('…')) return plain
  return CLOSERS.filter((closer) => opensWord(cut, closer))
    .map((closer) => plainOf(cut + closer))
    .filter((candidate) => candidate.length < plain.length)
    .reduce((best, candidate) => (candidate.length < best.length ? candidate : best), plain)
}
