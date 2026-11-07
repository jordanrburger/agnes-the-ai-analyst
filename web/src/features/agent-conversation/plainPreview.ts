const BLOCK_MARKER = /^\s{0,3}(?:#{1,6}|>|[-*+]|\d+[.)])\s+/gm
const IMAGE = /!\[([^\]]*)\]\([^)]*\)/g
const LINK = /\[([^\]]*)\]\([^)]*\)/g
const FENCED_EMPHASIS = /(^|[\s(])(__|[*_])(?=\S)(.+?)\2(?=$|[\s).,;:!?])/g
const PAIRED_MARKS = /\*\*|~~|`/g

export const plainPreview = (markdown: string): string =>
  markdown
    .replace(IMAGE, '$1')
    .replace(LINK, '$1')
    .replace(BLOCK_MARKER, '')
    .replace(PAIRED_MARKS, '')
    .replace(FENCED_EMPHASIS, '$1$3')
    .replace(/\s+/g, ' ')
    .trim()
