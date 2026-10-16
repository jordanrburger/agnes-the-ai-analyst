const MEBIBYTE = 1024 * 1024

export function formatSize(bytes: number): string {
  if (bytes >= MEBIBYTE) {
    return `${Math.floor((bytes / MEBIBYTE) * 10) / 10} MB`
  }
  if (bytes >= 1024) {
    return `${Math.floor(bytes / 1024)} KB`
  }
  return `${bytes} bytes`
}
