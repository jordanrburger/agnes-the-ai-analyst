import { formatTimestamp, parseTimestamp } from '../../patterns/timeFormat'
import { pluralize } from '../../patterns/pluralize'

export interface ChangeItem {
  id: string
  text: string
  href: string
  tone: 'found' | 'needs-you'
}

export interface ReadingVersion {
  number: number
  note?: string | null
  summary?: string | null
  author?: string | null
  author_user_id?: string | null
  at?: string | null
}

export interface ReadingBoot {
  id: string
  title: string
  url?: string | null
  head?: number | null
  status?: string | null
  viewer?: string | null
  live_data?: boolean
  versions: ReadingVersion[]
  last_read?: { version: number; at: string } | null
}

export interface ThreadLike {
  created_at?: string | null
  status?: string | null
  mine?: boolean | null
  author_user_id?: string | null
  replies?: { created_at?: string | null; author_user_id?: string | null }[] | null
}

export interface Seen {
  version: number
  at: string
}

export interface Changes {
  title: string
  meta: string | null
  items: ChangeItem[]
  quiet: string | null
  compare: { from: number; to: number } | null
}

const SEEN_PREFIX = 'agnes.artifact.seen.'

export function readSeen(id: string, storage: Pick<Storage, 'getItem'> | null): Seen | null {
  try {
    const raw = storage?.getItem(SEEN_PREFIX + id)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<Seen>
    if (typeof parsed.version !== 'number' || typeof parsed.at !== 'string') return null
    return { version: parsed.version, at: parsed.at }
  } catch {
    return null
  }
}

export function writeSeen(id: string, seen: Seen, storage: Pick<Storage, 'setItem'> | null): void {
  try {
    storage?.setItem(SEEN_PREFIX + id, JSON.stringify(seen))
  } catch {
    return
  }
}

export function baseline(boot: ReadingBoot, local: Seen | null): Seen | null {
  const server = boot.last_read ?? null
  if (!server) return local
  if (!local) return server
  const serverAt = parseTimestamp(server.at)?.getTime() ?? 0
  const localAt = parseTimestamp(local.at)?.getTime() ?? 0
  return localAt >= serverAt ? local : server
}

const when = (iso: string | null | undefined, now: Date) =>
  iso ? formatTimestamp(iso, { mode: 'relative', now }) : ''

function versionText(v: ReadingVersion, now: Date): string {
  const head = `Version ${v.number}${v.note?.trim() ? `: ${v.note.trim()}` : ''}`
  const who = [v.author?.trim(), when(v.at, now)].filter(Boolean).join(', ')
  return who ? `${head} · ${who}` : head
}

function after(iso: string | null | undefined, cutoff: number): boolean {
  const t = parseTimestamp(iso)?.getTime()
  return t !== undefined && t > cutoff
}

export function newComments(threads: ThreadLike[], seen: Seen, me: string | null): number {
  const cutoff = parseTimestamp(seen.at)?.getTime() ?? 0
  let count = 0
  for (const t of threads) {
    if (!t.mine && (!me || t.author_user_id !== me) && after(t.created_at, cutoff)) count += 1
    for (const r of t.replies ?? []) {
      if ((!me || r.author_user_id !== me) && after(r.created_at, cutoff)) count += 1
    }
  }
  return count
}

const plural = (n: number, one: string, many = `${one}s`) => pluralize(n, one, many)

export function whatChanged(
  boot: ReadingBoot,
  threads: ThreadLike[] | null,
  seen: Seen | null,
  now: Date = new Date(),
): Changes {
  const versions = [...boot.versions].sort((a, b) => b.number - a.number)
  const head = boot.head ?? versions[0]?.number ?? null
  const headRow = versions.find((v) => v.number === head) ?? versions[0]
  const open = (threads ?? []).filter((t) => t.status === 'open').length
  const me = boot.viewer ?? null

  if (seen) {
    const fresh = versions.filter(
      (v) => v.number > seen.version && (!me || v.author_user_id !== me),
    )
    const comments = threads ? newComments(threads, seen, me) : 0
    const since = when(seen.at, now)
    const known = versions.some((v) => v.number === seen.version)
    const compare =
      head !== null && known && seen.version < head ? { from: seen.version, to: head } : null
    if (fresh.length === 0 && comments === 0)
      return {
        title: 'What changed',
        meta: null,
        items: [],
        quiet: since
          ? `Nothing new since you last looked, ${since}.`
          : 'Nothing new since you last looked.',
        compare,
      }
    const items: ChangeItem[] = fresh.slice(0, 3).map((v) => ({
      id: `v${v.number}`,
      text: versionText(v, now),
      href: '#pd-versions',
      tone: 'found',
    }))
    if (fresh.length > 3)
      items.push({
        id: 'older',
        text: `${plural(fresh.length - 3, 'more version')} before that`,
        href: '#pd-versions',
        tone: 'found',
      })
    if (comments > 0)
      items.push({
        id: 'comments',
        text: `${plural(comments, 'new comment')}${open ? `, ${open} still open` : ''}`,
        href: '#pd-comments-section',
        tone: 'needs-you',
      })
    return {
      title: 'What changed',
      meta: since ? `Since you last looked, ${since}` : null,
      items,
      quiet: null,
      compare,
    }
  }

  const items: ChangeItem[] = versions.slice(0, 3).map((v) => ({
    id: `v${v.number}`,
    text: versionText(v, now),
    href: '#pd-versions',
    tone: 'found',
  }))
  if (open > 0)
    items.push({
      id: 'comments',
      text: `${plural(open, 'open comment')}`,
      href: '#pd-comments-section',
      tone: 'needs-you',
    })
  const previous = versions.find((v) => head !== null && v.number < head)
  return {
    title: 'What changed lately',
    meta: headRow?.at ? `Updated ${when(headRow.at, now)}` : null,
    items,
    quiet: items.length ? null : 'No versions yet.',
    compare: head !== null && previous ? { from: previous.number, to: head } : null,
  }
}
