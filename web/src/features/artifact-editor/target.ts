import type { EditorApi, PageChunk, WorkingCopy } from './api'

export interface DocTarget {
  artifactId: string
  pageId: string | null
}

export interface LiveVersion {
  number: number
  sourceType: string
}

export interface VersionText {
  text: string
  title: string | null
  representation: string
}

export function targetOf(copy: Pick<WorkingCopy, 'artifact_id' | 'page_id'>): DocTarget | null {
  return copy.artifact_id ? { artifactId: copy.artifact_id, pageId: copy.page_id ?? null } : null
}

export function newestOf(rows: readonly LiveVersion[]): LiveVersion | null {
  return rows.reduce<LiveVersion | null>(
    (best, row) => (best === null || row.number > best.number ? row : best),
    null,
  )
}

export async function readPinned(
  version: number,
  fetchChunk: (offset: number) => Promise<PageChunk>,
): Promise<VersionText> {
  const parts: PageChunk[] = []
  let offset: number | null = 0
  while (offset !== null) {
    const part: PageChunk = await fetchChunk(offset)
    const first = parts[0]
    if (
      part.version !== version ||
      part.offset !== offset ||
      (first !== undefined && part.sha256 !== first.sha256)
    ) {
      throw new Error('The page changed while loading. Open it again.')
    }
    parts.push(part)
    const next: number | null = part.next_offset ?? null
    if (next !== null && next <= offset) throw new Error('Could not finish reading the page.')
    offset = next
  }
  return {
    text: parts.map((part) => part.content).join(''),
    title: parts[0]?.title ?? null,
    representation: parts[0]?.representation ?? '',
  }
}

export function targetReader(api: EditorApi, target: DocTarget) {
  const { artifactId, pageId } = target
  return {
    liveVersions: async (): Promise<LiveVersion[]> => {
      if (pageId === null) {
        const list = await api.versions(artifactId)
        return list.data
          .filter((row) => row.state === 'live')
          .map((row) => ({ number: row.number, sourceType: row.source_type ?? '' }))
      }
      const rows = await api.pageVersions(artifactId, pageId)
      return rows.map((row) => ({ number: row.number, sourceType: row.source_type }))
    },
    text: (version: number): Promise<VersionText> =>
      pageId === null
        ? api.versionText(artifactId, version)
        : readPinned(version, (offset) => api.pageChunk(artifactId, pageId, version, offset)),
  }
}
