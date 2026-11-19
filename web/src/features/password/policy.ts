export const MIN_PASSWORD_LENGTH = 8

const WHITESPACE = new Set([
  0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x1f, 0x20, 0x85, 0xa0, 0x1680, 0x2000, 0x2001,
  0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a, 0x2028, 0x2029, 0x202f,
  0x205f, 0x3000,
])

export function passwordTooShort(password: string): boolean {
  const points = Array.from(password, (char) => char.codePointAt(0) ?? 0)
  let start = 0
  let end = points.length
  while (start < end && WHITESPACE.has(points[start] ?? 0)) start++
  while (end > start && WHITESPACE.has(points[end - 1] ?? 0)) end--
  return end - start < MIN_PASSWORD_LENGTH
}
