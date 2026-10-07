const MINTED_PATH = '/api/issues/[A-Za-z0-9_-]{1,128}/attachments/([A-Za-z0-9_-]{1,128})'
const LINKED = new RegExp('!?\\[[^\\]]*\\]\\(\\s*' + MINTED_PATH + '\\s*(?:"[^"]*")?\\)', 'g')
const BARE = new RegExp('(?<![(\\w/])' + MINTED_PATH + '(?![\\w/-])', 'g')

export const REMOVED_NOTE = 'Removed by support'

function escapeMarkdown(value: string): string {
  return value.replace(/[\\`*_[\]<>~]/g, '\\$&')
}

function placeholder(name: string): string {
  return '*' + escapeMarkdown(name || 'attachment') + ' — ' + REMOVED_NOTE + '*'
}

export function removedNames(removed: ReadonlyArray<Record<string, unknown>>): Map<string, string> {
  const names = new Map<string, string>()
  for (const entry of removed) {
    if (typeof entry.id === 'string') {
      names.set(entry.id, typeof entry.filename === 'string' ? entry.filename : '')
    }
  }
  return names
}

export function markRemovedAttachments(
  body: string,
  removed: ReadonlyArray<Record<string, unknown>>,
): string {
  const names = removedNames(removed)
  if (names.size === 0) return body
  const swap = (whole: string, id: string) =>
    names.has(id) ? placeholder(names.get(id) ?? '') : whole
  return body.replace(LINKED, swap).replace(BARE, swap)
}
