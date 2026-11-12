import type { FileUploadAccept } from '@keboola/design'

export interface MediaUpload {
  accept: string
  hint: string
}

export const acceptMap = (accept: string): FileUploadAccept | undefined => {
  const entries = accept
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean)
  const mimes = entries.filter((entry) => entry.includes('/'))
  const extensions = entries.filter((entry) => entry.startsWith('.'))
  const [first, ...rest] = mimes
  if (!first) return undefined
  return {
    [first]: extensions,
    ...Object.fromEntries(rest.map((mime): [string, string[]] => [mime, []])),
  }
}
