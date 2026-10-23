import type { AskContext } from '../../patterns/askContext'
import { artifactLabel } from './artifactPick'
import { splitAskContext } from './askContextBlock'

const FENCE_BEGIN = '<<<UNTRUSTED_ARTIFACT_CONTENT '
const FENCE_END = '<<<END_UNTRUSTED_ARTIFACT_CONTENT '
const SELECTION_LEAD = 'Selection from the document'
const ATTACHED_LEAD = 'Attached artifacts'
const RUN_LEAD = 'About a scheduled run'
const DAY_LEAD = "About an item from the person's day"
const UPLOAD_LINE =
  /^\[Attached (image|file): (uploads\/[^\]\n]+?) — (?:open it with the Read tool|read it from your working directory) before answering\.\]$/

export interface UserBlocks {
  artifacts: string[]
  run: string | null
  about: { kind: 'meeting' | 'issue'; label: string; url: string | null } | null
  askContext: AskContext | null
  files: string[]
  quote: string | null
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
  const kind: 'meeting' | 'issue' | null =
    payload.kind === 'meeting' ? 'meeting' : payload.kind === 'issue' ? 'issue' : null
  if (!kind) return null
  const key = kind === 'issue' && typeof payload.key === 'string' ? payload.key : ''
  const url =
    typeof payload.url === 'string' && payload.url.startsWith('https://') ? payload.url : null
  const label = [key, payload.title].filter(Boolean).join(' · ')
  return { about: { kind, label, url }, question: parsed.question }
}

const splitSelection = (text: string) => {
  const parsed = fenced(text, SELECTION_LEAD)
  const quote = parsed?.payload.quote
  return parsed && typeof quote === 'string' ? { quote, question: parsed.question } : null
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

export const userBlocks = (text: string): UserBlocks => {
  const attached = splitAttached(text)
  const afterAttached = attached?.question ?? text
  const run = splitRun(afterAttached)
  const afterRun = run?.question ?? afterAttached
  const day = run ? null : splitDay(afterRun)
  const afterDay = day?.question ?? afterRun
  const asked = splitAskContext(afterDay)
  const afterAsked = asked?.question ?? afterDay
  const uploads = splitUploads(afterAsked)
  const afterUploads = uploads.files.length > 0 ? uploads.rest : afterAsked
  const selection = splitSelection(afterUploads)
  return {
    artifacts: attached?.titles ?? [],
    run: run?.run ?? null,
    about: day?.about ?? null,
    askContext: asked?.context ?? null,
    files: uploads.files,
    quote: selection?.quote ?? null,
    question: selection?.question ?? afterUploads,
    rewritten: attached !== null || run !== null || day !== null || uploads.files.length > 0,
  }
}
