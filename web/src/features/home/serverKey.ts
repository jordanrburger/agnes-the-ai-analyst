const FALLBACK = 'agnes'
const MAX_LENGTH = 20

export function serverKey(brand: string): string {
  const slug = brand
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
  return slug.slice(0, MAX_LENGTH).replace(/-+$/g, '') || FALLBACK
}

export const CODEX_SERVER_KEY = 'agnes_server'

export function verifyQuestion(brand: string): string {
  return `Using ${brand}, what can you see for me?`
}
