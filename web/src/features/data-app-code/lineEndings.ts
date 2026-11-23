export function usesCrlf(text: string): boolean {
  return text.includes('\r\n') && !/(^|[^\r])\n/.test(text)
}

export function toLf(text: string): string {
  return text.replace(/\r\n/g, '\n')
}

export function toCrlf(text: string): string {
  return toLf(text).replace(/\n/g, '\r\n')
}

export function forSave(text: string, crlf: boolean): string {
  return crlf ? toCrlf(text) : text
}
