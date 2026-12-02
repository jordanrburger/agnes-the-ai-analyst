export interface PickedLines {
  from: number
  to: number
}

export function pickedLines(
  fileText: string,
  selected: string,
  startLineText: string | null,
): PickedLines | null {
  const needle = selected.replace(/\r\n/g, '\n').replace(/\n+$/, '')
  if (!needle.trim()) return null
  const haystack = fileText.replace(/\r\n/g, '\n')
  const lines = haystack.split('\n')
  const starts: number[] = []
  for (let at = haystack.indexOf(needle); at !== -1; at = haystack.indexOf(needle, at + 1)) {
    starts.push(at)
  }
  if (starts.length === 0) return null
  const lineOf = (index: number) => haystack.slice(0, index).split('\n').length
  const hinted = starts.find((at) => lines[lineOf(at) - 1] === startLineText)
  const from = lineOf(hinted ?? starts[0] ?? 0)
  return { from, to: from + needle.split('\n').length - 1 }
}

export function askLabel(path: string, picked: PickedLines): string {
  return picked.from === picked.to
    ? `${path} · line ${picked.from}`
    : `${path} · lines ${picked.from}–${picked.to}`
}

export function askId(slug: string, sha: string, path: string, picked: PickedLines): string {
  return `${slug}@${sha}:${path}#L${picked.from}-L${picked.to}`
}
