import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'
import { formatBytes as bytesText } from '../../patterns/numberFormat'
import { currentBrand } from '../../brand'
type Rec = Record<string, unknown>

export interface ApprovalCard {
  title?: string
  quote?: string
  quoteContext?: string
  body?: string
  bodyFormat: 'markdown' | 'html' | 'text'
  cutNotice?: string
}

export interface ApprovalQuery {
  name: string
  description?: string
  limit?: string
  sql: string
  cut?: boolean
}

export interface ApprovalPreview {
  kind: 'comment' | 'reply' | 'version' | 'action'
  question: string
  allowLabel: string
  denyLabel: string
  danger: boolean
  warnings: string[]
  refusal?: string
  notes: string[]
  card?: ApprovalCard
  markdownExport?: { label: string; text: string; cutNotice?: string }
  listing?: string
  queries: ApprovalQuery[]
  queriesNote?: string
  facts: { label: string; value: string }[]
  /** The facts are the decision itself (an app's declared wording): show them, not behind Details. */
  factsOpen?: boolean
  /** The app an app write runs in; the card's header names it, so its "Runs in … as you" note is left out. */
  appLabel?: string
  link?: { href: string; label: string }
  message?: string
  destructive?: boolean
}

interface Part {
  text: string
  strong?: boolean
  em?: boolean
  quote?: boolean
  href?: string
}

const UNREADABLE = 'an artifact you cannot open'
const MAX_NAMES = 10
const QUOTE_IN_TITLE_MAX = 60
const KIND_NOUNS: Record<string, string> = {
  comment: 'comment',
  reply: 'reply',
  version: 'version',
}

const BUTTONS: Record<string, readonly [string, string, boolean?]> = {
  plan: ['Approve plan', 'Keep planning'],
  Bash: ['Run', "Don't run"],
  comment: ['Post comment', "Don't post"],
  reply: ['Post reply', "Don't post"],
  version: ['Publish version', "Don't publish"],
  artifact_create: ['Publish', "Don't publish"],
  artifact_share: ['Share', "Don't share"],
  artifact_unshare: ['Stop sharing', 'Keep sharing'],
  artifact_password: ['Set password', "Don't set"],
  artifact_rotate_link: ['Replace link', 'Keep link'],
  artifact_trash: ['Move to trash', 'Keep it', true],
  artifact_restore: ['Restore', 'Leave in trash'],
  artifact_purge: ['Delete forever', 'Keep it', true],
  artifact_version_delete: ['Delete version', 'Keep it', true],
  artifact_comment_delete: ['Delete comment', 'Keep it', true],
  artifact_decision_delete: ['Delete decision', 'Keep it', true],
  artifact_watch_channel_remove: ['Delete channel', 'Keep it', true],
  artifact_settings: ['Apply changes', "Don't change"],
  artifact_data_settings: ['Apply changes', "Don't change"],
  artifact_webhook_add: ['Connect', "Don't connect"],
  artifact_webhook_remove: ['Disconnect', 'Keep connected'],
  workflow_update: ['Save version', "Don't save"],
}

const CLEARING_BUTTONS: Record<string, readonly [string, string, boolean?]> = {
  artifact_password: ['Remove password', 'Keep password'],
}

const rec = (value: unknown): Rec | null =>
  value !== null && typeof value === 'object' && !Array.isArray(value) ? { ...value } : null

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

const isInt = (value: unknown): value is number =>
  typeof value === 'number' && Number.isInteger(value)

const strings = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((s): s is string => typeof s === 'string' && s !== '') : []

const httpUrl = (value: unknown): string | null =>
  typeof value === 'string' && /^https?:\/\//i.test(value) ? value : null

const quoted = (s: string) => `“${s}”`

const formatBytes = (n: unknown): string | null => (isInt(n) && n >= 0 ? bytesText(n) : null)

const formatRows = (n: unknown): string | null => (isInt(n) && n > 0 ? formatNumber(n) : null)

const names = (list: unknown): string => {
  if (!Array.isArray(list)) return ''
  const shown = list.slice(0, MAX_NAMES).map(String).join(', ')
  return shown + (list.length > MAX_NAMES ? ', …' : '')
}

const cutNotice = (what: string, shown: number, total: number | null): string => {
  if (total === null || total <= shown) {
    return `${what} is longer than shown here; the rest is not shown and cannot be inspected on this card.`
  }
  return `${what} is longer than shown here; the remaining ${formatNumber(total - shown)} characters are not shown and cannot be inspected on this card.`
}

const changedQuery = (entry: unknown): string | null => {
  if (typeof entry === 'string') return entry
  const e = rec(entry)
  if (!e || typeof e.name !== 'string') return null
  const what: string[] = []
  if (e.sql === true) what.push('SQL changed')
  if (e.description === true) what.push('description changed')
  const limit = rec(e.max_rows)
  if (limit && (formatRows(limit.from) || formatRows(limit.to))) {
    what.push(
      `row limit ${formatRows(limit.from) ?? 'instance limit'} → ${formatRows(limit.to) ?? 'instance limit'}`,
    )
  }
  return e.name + (what.length ? ` (${what.join(', ')})` : '')
}

const changedNames = (list: unknown): string => {
  if (!Array.isArray(list)) return ''
  const shown = list
    .slice(0, MAX_NAMES)
    .map(changedQuery)
    .filter((s): s is string => Boolean(s))
  return shown.join(' and ') + (list.length > MAX_NAMES ? ' and …' : '')
}

const changeSummary = (preview: Rec): string | null => {
  const change = rec(preview.change)
  if (!change) return null
  const page = formatBytes(change.new_html_bytes)
  if (!page) return null
  let out = `The new version's page is ${page}`
  const basePage = formatBytes(change.base_html_bytes)
  if (basePage) out += `; the current one's is ${basePage}`
  out += '.'
  const source = formatBytes(change.new_source_bytes)
  if (source) {
    const baseSource =
      isInt(change.base_source_bytes) && change.base_source_bytes > 0
        ? formatBytes(change.base_source_bytes)
        : null
    out += ` Its Markdown source is ${source}${baseSource ? `; the current one's is ${baseSource}.` : ' (the current version keeps none).'}`
  }
  return out
}

const actionsNote = (preview: Rec): string | null => {
  const list = preview.actions
  if (!Array.isArray(list)) return null
  if (!list.length) return 'Removes all report actions.'
  const items = list.map((item) => {
    const a = rec(item) ?? {}
    const inputsRec = rec(a.inputs)
    const inputs = inputsRec
      ? Object.keys(inputsRec)
          .map((k) => `${k}=${String(inputsRec[k])}`)
          .join(', ')
      : ''
    return `${String(a.label || a.id)} (agent ${String(a.agent_id)}${inputs ? `; inputs ${inputs}` : ''}): ${String(a.task)}${a.task_truncated ? ' [truncated]' : ''}`
  })
  return `Declares ${pluralize(list.length, 'report action', 'report actions')}: ${items.join('; ')}`
}

const liveDataNote = (preview: Rec): string | null => {
  const ld = rec(preview.live_data)
  if (!ld) return null
  const submitted = isInt(ld.submitted) ? ld.submitted : 0
  if (ld.comparable !== true) {
    if (submitted > 0) {
      return `Changes live data: ${pluralize(submitted, 'query', 'queries')}; the current version's queries could not be compared — review them before allowing.`
    }
    return "May change live data: this version carries no queries and the current version's could not be checked — review before allowing."
  }
  const current = isInt(ld.current) ? ld.current : 0
  const carried = isInt(ld.inherited_from)
    ? `Live data is carried forward from version ${ld.inherited_from}: `
    : null
  const added = Array.isArray(ld.added) ? ld.added : []
  const removed = Array.isArray(ld.removed) ? ld.removed : []
  const changed = Array.isArray(ld.changed) ? ld.changed : []
  if (submitted === 0 && current > 0) {
    return `${carried ? `${carried}none; ` : 'Removes live data: '}the current version's ${pluralize(current, 'query', 'queries')} (${names(removed)}) are not carried by this one.`
  }
  if (current === 0 && submitted > 0) {
    return `${carried ?? 'Adds live data: '}${pluralize(submitted, 'query', 'queries')} (${names(added)}); the current version has none.`
  }
  if (!added.length && !removed.length && !changed.length) {
    return `${carried ?? 'Live data is unchanged: '}the same ${pluralize(submitted, 'query', 'queries')} as the current version.`
  }
  const parts: string[] = []
  if (added.length)
    parts.push(`adds ${pluralWord(added.length, 'the query ', 'the queries ')}${names(added)}`)
  if (removed.length) parts.push(`removes ${names(removed)}`)
  if (changed.length) parts.push(`changes ${changedNames(changed)}`)
  return `${carried ?? 'Changes live data: '}${parts.join('; ')}. The version carries ${pluralize(submitted, 'query', 'queries')}; the current one has ${current}.`
}

const queriesOmittedNote = (omitted: unknown): string | null =>
  isInt(omitted) && omitted > 0
    ? `${pluralize(omitted, 'more query is', 'more queries are')} not shown here.`
    : null

const queryList = (list: unknown): ApprovalQuery[] => {
  if (!Array.isArray(list)) return []
  return list.flatMap((item) => {
    const q = rec(item)
    if (!q || typeof q.name !== 'string') return []
    const rows = formatRows(q.max_rows)
    const out: ApprovalQuery = { name: q.name, sql: typeof q.sql === 'string' ? q.sql : '' }
    const description = text(q.description)
    if (description) out.description = description
    if (rows) out.limit = `Up to ${rows} rows`
    if (q.sql_truncated === true) out.cut = true
    return [out]
  })
}

const quoteContext = (preview: Rec): string | undefined => {
  if (preview.kind !== 'comment') return undefined
  const before = text(preview.quote_prefix)
  const after = text(preview.quote_suffix)
  if (!before && !after) return undefined
  const parts: string[] = []
  if (before) parts.push(`after ${quoted(before)}`)
  if (after) parts.push(`before ${quoted(after)}`)
  return `Found ${parts.join(' and ')}.`
}

const requireHeadNote = (preview: Rec): string | null => {
  if (preview.kind !== 'version' || preview.require_head !== true) return null
  const base = isInt(preview.base_version)
    ? `version ${preview.base_version}`
    : 'the version it was built on'
  return `Publishes only if ${base} is still the latest; otherwise the write is refused.`
}

const refusalText = (preview: Rec): string | null => {
  const list = strings(preview.refusals)
  if (!list.length) return null
  const noun = typeof preview.kind === 'string' ? (KIND_NOUNS[preview.kind] ?? 'write') : 'write'
  return `This ${noun} will be refused: ${list.join('; ')}.`
}

const ignoredLines = (preview: Rec): string[] =>
  (Array.isArray(preview.ignored) ? preview.ignored : []).flatMap((item) => {
    const e = rec(item)
    if (!e || typeof e.name !== 'string') return []
    const reason = typeof e.reason === 'string' && e.reason ? ` (${e.reason})` : ''
    return [`Ignored: ${e.name}${reason}.`]
  })

const listingLine = (preview: Rec): string | null => {
  const summary = text(preview.summary)
  const keywords = strings(preview.keywords)
  if (!summary && !keywords.length) return null
  const parts: string[] = []
  if (summary) parts.push(`summary ${quoted(summary)}`)
  if (keywords.length) parts.push(`keywords ${keywords.join(', ')}`)
  return `Listing: ${parts.join(' · ')}`
}

const listingNote = (preview: Rec): string | null => {
  const notes: string[] = []
  if (preview.summary_truncated === true) notes.push('The summary is longer than shown here')
  if (isInt(preview.keywords_omitted) && preview.keywords_omitted > 0) {
    notes.push(
      `${notes.length ? 'and ' : ''}${pluralize(preview.keywords_omitted, 'more keyword is', 'more keywords are')} not shown`,
    )
  }
  return notes.length ? `${notes.join(', ')}.` : null
}

const extraLines = (preview: Rec): string[] =>
  (Array.isArray(preview.extra) ? preview.extra : []).flatMap((item) => {
    const e = rec(item)
    if (!e || typeof e.name !== 'string') return []
    const value = typeof e.value === 'string' ? e.value : ''
    return [`Also sets ${e.name}: ${value}${e.truncated === true ? '… (cut)' : ''}`]
  })

const contentRefNote = (value: unknown, label: string): string | null => {
  const cs = rec(value)
  if (!cs) return null
  const next = text(cs.new)
  const removed = text(cs.base) ?? text(cs.current)
  const unverified = cs.verified === false ? ' It could not be verified here.' : ''
  if (cs.change === 'cleared') {
    return removed ? `${label}: none — this version removes ${removed}.` : `${label}: none.`
  }
  if (cs.change === 'inherited') {
    return next ? `${label}: ${next} (kept from the base version).${unverified}` : null
  }
  return next ? `${label}: ${next}.${unverified}` : null
}

const designSystemNote = (value: unknown): string | null => {
  const ds = rec(value)
  if (!ds) return null
  const next = text(ds.new)
  const current = text(ds.current)
  const base = text(ds.base)
  const unverified = ds.verified === false ? ' It could not be verified here.' : ''
  if (ds.change === 'inherited') {
    if (next) return `Design system: ${next} (kept from the base version).${unverified}`
    if (ds.verified === false) {
      return 'Design system: kept from the base version, which could not be read here to name it.'
    }
    return current
      ? `Design system: none (the base version has none); the current version uses ${current}.`
      : null
  }
  if (ds.change === 'cleared') {
    const removed = base ?? current
    return removed
      ? `Design system: none — this version removes ${removed}.`
      : 'Design system: none.'
  }
  if (ds.changed !== true && ds.changed !== false) {
    return next ? `Design system: ${next}.${unverified}` : null
  }
  if (ds.changed === false) return `Design system: ${next ?? 'none'} (unchanged).${unverified}`
  if (next && current) {
    return `Design system: ${next} (the current version uses ${current}).${unverified}`
  }
  if (next) return `Design system: ${next} (the current version has none).${unverified}`
  return null
}

const fieldNotice = (preview: Rec): string | null => {
  const cut: string[] = []
  if (preview.title_truncated === true) cut.push('the title')
  if (preview.quote_truncated === true) cut.push('the quoted passage')
  if (preview.quote_prefix_truncated === true || preview.quote_suffix_truncated === true) {
    cut.push('the text around the quote')
  }
  if (preview.note_truncated === true) cut.push('the note')
  if (!cut.length) return null
  const subject = cut.join(' and ')
  return `${subject.charAt(0).toUpperCase()}${subject.slice(1)}${cut.length > 1 ? ' are' : ' is'} longer than shown here; the rest cannot be previewed.`
}

const baseNote = (preview: Rec): string | null => {
  if (preview.kind !== 'version' || preview.base_stale !== true) return null
  if (!isInt(preview.base_version) || !isInt(preview.version)) return null
  return `Built on version ${preview.base_version}; the current version is ${preview.version}.`
}

const bodyCutNotice = (preview: Rec, what: string): string | null => {
  if (preview.body_truncated !== true) return null
  const shown = typeof preview.body === 'string' ? preview.body.length : 0
  return cutNotice(what, shown, isInt(preview.body_total_chars) ? preview.body_total_chars : null)
}

const markdownSource = (preview: Rec) => text(preview.markdown_source)

const sourceCutNotice = (preview: Rec): string | undefined => {
  const source = markdownSource(preview)
  if (!source || preview.markdown_source_truncated !== true) return undefined
  const total = isInt(preview.markdown_source_total_chars)
    ? preview.markdown_source_total_chars
    : null
  return cutNotice('The Markdown export', source.length, total)
}

const sentenceParts = (preview: Rec): Part[] => {
  const target: Part =
    preview.readable && text(preview.artifact_title)
      ? {
          text: String(preview.artifact_title),
          em: true,
          href: httpUrl(preview.artifact_url) ?? undefined,
        }
      : { text: UNREADABLE }
  const parts: Part[] = []
  if (preview.kind === 'comment') {
    parts.push({ text: preview.quote ? 'comment on a passage' : 'post a comment', strong: true })
    parts.push({ text: ' on ' }, target)
    if (isInt(preview.version)) parts.push({ text: ` (version ${preview.version})` })
  } else if (preview.kind === 'reply') {
    parts.push({ text: 'reply', strong: true })
    const label = text(preview.thread_label)
    if (label) {
      parts.push({ text: ' to the comment “' }, { text: label, quote: true }, { text: '” on ' })
    } else {
      parts.push({ text: ' to a comment on ' })
    }
    parts.push(target)
  } else {
    parts.push({
      text: isInt(preview.new_version)
        ? `publish version ${preview.new_version}`
        : 'publish a new version',
      strong: true,
    })
    parts.push({ text: ' of ' }, target)
    if (isInt(preview.version)) {
      parts.push({
        text:
          preview.head_pinned === true
            ? ` (readers keep seeing pinned version ${preview.version})`
            : ` (replacing version ${preview.version})`,
      })
    }
  }
  parts.push({ text: '.' })
  return parts
}

const actionParts = (preview: Rec): Part[] =>
  (Array.isArray(preview.sentence) ? preview.sentence : []).flatMap((item) => {
    const p = rec(item)
    return p && typeof p.text === 'string' ? [{ text: p.text, quote: p.quote === true }] : []
  })

const longQuote = (parts: Part[]) =>
  parts.findIndex((p) => p.quote === true && p.text.length > QUOTE_IN_TITLE_MAX)

const quotedTail = (parts: Part[]): { title: Part[]; message?: string } => {
  const at = longQuote(parts)
  if (at === -1) return { title: parts }
  const lead = parts
    .slice(0, at)
    .map((p) => /:\s*$/.test(p.text))
    .lastIndexOf(true)
  if (lead === -1) return { title: parts }
  const before = parts[lead]?.text.replace(/:\s*$/, '') ?? ''
  return {
    title: [...parts.slice(0, lead), ...(before ? [{ text: before }] : [])],
    message: parts[at]?.text,
  }
}

const question = (parts: Part[]): string => {
  const sentence = parts
    .map((p) => p.text)
    .join('')
    .trim()
    .replace(/[.?]$/, '')
  return sentence ? `${sentence.charAt(0).toUpperCase()}${sentence.slice(1)}?` : 'Allow this?'
}

export const plainToolName = (tool: string): string => {
  const match = /^mcp__.+?__(.+)$/.exec(tool)
  return match?.[1] ?? tool
}

export const approvalButtons = (
  key: string,
  kind?: string,
  args?: Rec,
): { allowLabel: string; denyLabel: string; danger: boolean } => {
  const clearing = args?.clear === true && Object.hasOwn(CLEARING_BUTTONS, key)
  const entry = clearing
    ? CLEARING_BUTTONS[key]
    : Object.hasOwn(BUTTONS, key)
      ? BUTTONS[key]
      : kind && Object.hasOwn(BUTTONS, kind)
        ? BUTTONS[kind]
        : undefined
  return entry
    ? { allowLabel: entry[0], denyLabel: entry[1], danger: entry[2] === true }
    : { allowLabel: 'Allow', denyLabel: 'Deny', danger: false }
}

const compact = (notes: (string | null | undefined)[]): string[] =>
  notes.filter((n): n is string => typeof n === 'string' && n !== '')

const describeAction = (preview: Rec, who: string, args?: Rec): ApprovalPreview | null => {
  if (!text(preview.headline)) return null
  const body = text(preview.body)
  const format =
    preview.body_format === 'html'
      ? 'html'
      : preview.body_format === 'markdown'
        ? 'markdown'
        : 'text'
  const refusals = strings(preview.refusals)
  const source = markdownSource(preview)
  const href = preview.readable ? httpUrl(preview.artifact_url) : null
  const tool = typeof preview.tool === 'string' ? plainToolName(preview.tool) : ''
  const sentence = quotedTail(actionParts(preview))
  const out: ApprovalPreview = {
    kind: 'action',
    question: question(sentence.title),
    ...approvalButtons(tool, 'action', args),
    // An app's write declares its own verb ("Accept", "Certify"); it replaces the generic Allow.
    ...(text(preview.allow_label)
      ? { allowLabel: text(preview.allow_label) as string, denyLabel: 'Not now', factsOpen: true }
      : {}),
    ...(text(preview.app_label) ? { appLabel: text(preview.app_label) as string } : {}),
    warnings: strings(preview.warnings),
    notes: text(preview.app_label)
      ? strings(preview.notes).filter((note) => !/^Runs in .+ as you\.$/.test(note))
      : strings(preview.notes),
    queries: queryList(preview.queries),
    facts: factList(preview.facts),
  }
  if (sentence.message) out.message = sentence.message
  if (preview.destructive === true) out.destructive = true
  if (refusals.length) {
    out.refusal = `This request will fail even if you allow it: ${refusals.join('; ')}. Deny it and ask ${who} again.`
  }
  if (body) {
    out.card = { body, bodyFormat: format }
    const notice = bodyCutNotice(preview, text(preview.body_label) ?? 'The document')
    if (notice) out.card.cutNotice = notice
  }
  if (source) {
    out.markdownExport = {
      label: 'Markdown export',
      text: source,
      cutNotice: sourceCutNotice(preview),
    }
  }
  const omitted = queriesOmittedNote(preview.queries_omitted)
  if (omitted) out.queriesNote = omitted
  if (href) out.link = { href, label: 'Open the artifact' }
  return out
}

const factList = (value: unknown) =>
  (Array.isArray(value) ? value : []).flatMap((item) => {
    const f = rec(item)
    return f && typeof f.label === 'string' && typeof f.value === 'string'
      ? [{ label: f.label, value: f.value }]
      : []
  })

const describeWrite = (preview: Rec, kind: 'comment' | 'reply' | 'version'): ApprovalPreview => {
  const title = text(preview.title)
  const titleLabel =
    title && kind === 'version' ? (preview.title_changed ? 'New title' : 'Title') : null
  const quote = text(preview.quote)
  const note = text(preview.note)
  const body = text(preview.body)
  const source = markdownSource(preview)
  const href = preview.readable ? httpUrl(preview.artifact_url) : null
  const liveData = rec(preview.live_data)
  const notes = compact([
    note ? `Note: ${note}` : null,
    title && titleLabel ? `${titleLabel}: ${title}` : null,
    baseNote(preview),
    requireHeadNote(preview),
    kind === 'version' &&
    preview.body_format === 'html' &&
    preview.markdown_source_provided === true
      ? 'HTML page; the Markdown source is kept alongside it.'
      : null,
    changeSummary(preview),
    listingNote(preview),
    fieldNotice(preview),
    designSystemNote(preview.design_system),
    contentRefNote(preview.content_system, 'Content system'),
    contentRefNote(preview.writing_style, 'Writing style'),
    liveDataNote(preview),
    actionsNote(preview),
    ...extraLines(preview),
    ...ignoredLines(preview),
  ])
  const out: ApprovalPreview = {
    kind,
    question: question(sentenceParts(preview)),
    ...approvalButtons('', kind),
    warnings: strings(preview.warnings),
    notes,
    queries: queryList(liveData?.queries),
    facts: factList(preview.facts),
  }
  const refusal = refusalText(preview)
  if (refusal) out.refusal = refusal
  const cardTitle = title && !titleLabel ? title : undefined
  if (cardTitle || quote || body) {
    out.card = { bodyFormat: preview.body_format === 'html' ? 'text' : 'markdown' }
    if (cardTitle) out.card.title = cardTitle
    if (quote) out.card.quote = quote
    if (body) out.card.body = body
    const notice = bodyCutNotice(preview, kind === 'version' ? 'The new version' : 'The comment')
    if (notice) out.card.cutNotice = notice
    const context = quoteContext(preview)
    if (context) out.card.quoteContext = context
  }
  if (source) {
    out.markdownExport = {
      label:
        preview.markdown_source_same_as_page === true
          ? 'Markdown export (same text as the page)'
          : 'Markdown export',
      text: source,
      cutNotice: sourceCutNotice(preview),
    }
  }
  const listing = listingLine(preview)
  if (listing) out.listing = listing
  const omitted = queriesOmittedNote(liveData?.queries_omitted)
  if (omitted) out.queriesNote = omitted
  if (href) {
    out.link = { href, label: kind === 'version' ? 'Open current version' : 'Open the artifact' }
  }
  return out
}

export const describePreview = (
  preview: unknown,
  brand: string,
  args?: Rec,
): ApprovalPreview | null => {
  const p = rec(preview)
  if (!p) return null
  const who = brand.trim() || currentBrand().full
  if (p.kind === 'action') return describeAction(p, who, args)
  if (p.kind === 'comment' || p.kind === 'reply' || p.kind === 'version') {
    return describeWrite(p, p.kind)
  }
  return null
}
