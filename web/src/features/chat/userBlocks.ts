import type { AskContext } from '../../patterns/askContext'
import { artifactLabel } from './artifactPick'
import { splitAskContext } from './askContextBlock'
import { dayChip, type DayChip } from './dayContext'
import { splitViewContext } from './genui/viewContext'

const FENCE_BEGIN = '<<<UNTRUSTED_ARTIFACT_CONTENT '
const FENCE_END = '<<<END_UNTRUSTED_ARTIFACT_CONTENT '
const SELECTION_LEAD = 'Selection from the document'
const ATTACHED_LEAD = 'Attached artifacts'
const RUN_LEAD = 'About a scheduled run'
const DAY_LEAD = "About an item from the person's day"
const WORKING_COPY_LEAD = "From the workflow's diagram editor"
const REPLY_LEAD = 'Replying to your earlier message'
const OWN_REPLY_LEAD = 'Replying to my own earlier message'
const UPLOAD_LINE =
  /^\[Attached (image|file): (uploads\/[^\]\n]+?) — (?:open it with the Read tool|read it from your working directory) before answering\.\]$/

export interface UserBlocks {
  artifacts: string[]
  run: string | null
  about: DayChip | null
  askContext: AskContext | null
  view: { title: string; state: string } | null
  files: string[]
  quote: string | null
  replyTo: string | null
  question: string
  rewritten: boolean
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const fenced = (text: string, lead: string) => {
  if (!text.startsWith(lead)) return null
  const open = text.indexOf(`\n${FENCE_BEGIN}`)
  if (open < 0) return null
  const nonceStart = open + 1 + FENCE_BEGIN.length
  const nonceEnd = text.indexOf('>>>', nonceStart)
  if (nonceEnd < 0) return null
  const closeLine = `\n${FENCE_END}${text.slice(nonceStart, nonceEnd)}>>>`
  const close = text.indexOf(closeLine, nonceEnd)
  if (close < 0) return null
  try {
    const payload: unknown = JSON.parse(text.slice(nonceEnd + 4, close))
    if (!isRecord(payload)) return null
    return { payload, question: text.slice(close + closeLine.length).replace(/^\n+/, '') }
  } catch {
    return null
  }
}

const splitAttached = (text: string) => {
  const parsed = fenced(text, ATTACHED_LEAD)
  const list = parsed?.payload.artifacts
  if (!parsed || !Array.isArray(list) || list.length === 0) return null
  const titles: string[] = []
  for (const item of list) {
    if (!isRecord(item) || typeof item.ref !== 'string') return null
    titles.push(
      artifactLabel({
        ref: item.ref,
        title: typeof item.title === 'string' ? item.title : null,
        version: typeof item.version === 'number' ? item.version : null,
      }),
    )
  }
  return { titles, question: parsed.question }
}

const splitWorkingCopy = (text: string) => {
  const parsed = fenced(text, WORKING_COPY_LEAD)
  const { payload } = parsed ?? {}
  if (!parsed || !payload) return null
  if (typeof payload.artifact_id !== 'string' || typeof payload.yaml !== 'string') return null
  return parsed.question
}

const splitRun = (text: string) => {
  const parsed = fenced(text, RUN_LEAD)
  const { payload } = parsed ?? {}
  if (!parsed || !payload || typeof payload.run_id !== 'string') return null
  const headline = typeof payload.headline === 'string' && payload.headline ? payload.headline : ''
  return { run: headline || payload.run_id, question: parsed.question }
}

const splitDay = (text: string) => {
  const parsed = fenced(text, DAY_LEAD)
  const { payload } = parsed ?? {}
  if (!parsed || !payload || typeof payload.title !== 'string') return null
  const kind: 'meeting' | 'issue' | 'documents' | null =
    payload.kind === 'meeting' || payload.kind === 'issue' || payload.kind === 'documents'
      ? payload.kind
      : null
  if (!kind) return null
  const about = dayChip({
    kind,
    title: payload.title,
    key: payload.key,
    start: payload.start,
    all_day: payload.all_day,
    url: payload.url,
  })
  return { about, question: parsed.question }
}

const splitSelection = (text: string) => {
  const parsed = fenced(text, SELECTION_LEAD)
  const quote = parsed?.payload.quote
  return parsed && typeof quote === 'string' ? { quote, question: parsed.question } : null
}

const splitReply = (text: string) => {
  const parsed = fenced(text, REPLY_LEAD) ?? fenced(text, OWN_REPLY_LEAD)
  const quoted = parsed?.payload.text
  return parsed && typeof quoted === 'string' ? { quoted, question: parsed.question } : null
}

const splitUploads = (text: string) => {
  const files: string[] = []
  const kept: string[] = []
  let afterLine = false
  for (const line of text.split('\n')) {
    const hit = UPLOAD_LINE.exec(line.trim())
    if (hit?.[2]) {
      files.push(hit[2].slice(hit[2].lastIndexOf('/') + 1))
      while (kept.length > 0 && !kept[kept.length - 1]?.trim()) kept.pop()
      afterLine = true
    } else if (afterLine && !line.trim()) {
      continue
    } else {
      afterLine = false
      kept.push(line)
    }
  }
  return { files, rest: kept.join('\n').trim() }
}

export const withoutWorkingCopy = (text: string) => {
  const attached = splitAttached(text)
  const inner = attached?.question ?? text
  const stripped = splitWorkingCopy(inner)
  if (stripped === null) return text
  return attached ? `${text.slice(0, text.length - inner.length)}${stripped}` : stripped
}

export const userBlocks = (text: string): UserBlocks => {
  const attached = splitAttached(text)
  const afterAttached = attached?.question ?? text
  const copied = splitWorkingCopy(afterAttached)
  const afterCopy = copied ?? afterAttached
  const run = splitRun(afterCopy)
  const afterRun = run?.question ?? afterCopy
  const day = run ? null : splitDay(afterRun)
  const afterDay = day?.question ?? afterRun
  const viewFirst = splitViewContext(afterDay)
  const afterViewFirst = viewFirst?.question ?? afterDay
  const asked = splitAskContext(afterViewFirst)
  const afterAskedRaw = asked?.question ?? afterViewFirst
  const viewAfter = viewFirst ? null : splitViewContext(afterAskedRaw)
  const afterAsked = viewAfter?.question ?? afterAskedRaw
  const uploads = splitUploads(afterAsked)
  const afterUploads = uploads.files.length > 0 ? uploads.rest : afterAsked
  const selection = splitSelection(afterUploads)
  const viewInQuote =
    selection && !viewFirst && !viewAfter ? splitViewContext(selection.question) : null
  const beforeReply = viewInQuote?.question ?? selection?.question ?? afterUploads
  const reply = splitReply(beforeReply)
  return {
    artifacts: attached?.titles ?? [],
    run: run?.run ?? null,
    about: day?.about ?? null,
    askContext: asked?.context ?? null,
    view: viewFirst?.view ?? viewAfter?.view ?? viewInQuote?.view ?? null,
    files: uploads.files,
    quote: selection?.quote ?? null,
    replyTo: reply?.quoted ?? null,
    question: reply?.question ?? beforeReply,
    rewritten: attached !== null || run !== null || day !== null || uploads.files.length > 0,
  }
}
