const FALLBACK = 'agnes'

export function serverKey(brand: string): string {
  const slug = brand
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
  return slug || FALLBACK
}

export function codexServerKey(brand: string): string {
  return `${serverKey(brand).replace(/-/g, '_')}_server`
}

export function verifyQuestion(brand: string): string {
  return `Using ${brand}, what can you see for me?`
}
