import type { ReactNode } from 'react'
import { Note } from '../../patterns'
import type { FleaViewer, FleaViewerSubmission } from './types'

const BLOCKED = ['blocked_inline', 'blocked_llm', 'review_error']
const PENDING = ['pending_inline', 'pending_llm', 'pending']

const FIELD_LABEL: Record<string, string> = {
  'frontmatter.description': 'Description (top of the file, after `description:`)',
  'plugin.json.description': 'Description (in `.claude-plugin/plugin.json`)',
  description: 'Description (on the upload form)',
  body: 'Content (rest of the file after the description line)',
}

const CODE_LABEL: Record<string, string> = {
  empty: 'is missing',
  too_short: 'is too short',
  low_word_count: 'needs more distinct words',
  placeholder_text: 'still has placeholder text (TODO, template, etc.)',
  body_too_short: 'is too short',
}

type Bag = Record<string, unknown>
const bag = (v: unknown): Bag =>
  typeof v === 'object' && v !== null && !Array.isArray(v) ? (v as Bag) : {}
const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : [])
const text = (v: unknown): string => (typeof v === 'string' ? v : v == null ? '' : String(v))

function capped(items: unknown[], cap: number, line: (item: Bag) => string): string[] {
  const lines = items.slice(0, cap).map((i) => line(bag(i)))
  if (items.length > cap) lines.push(`… and ${items.length - cap} more`)
  return lines
}

function inlineLines(sub: FleaViewerSubmission | null, withManifest: boolean): string[] {
  const ic = bag(sub?.inline_checks)
  return [
    ...(withManifest ? list(bag(ic.manifest).issues).map((i) => `manifest: ${text(i)}`) : []),
    ...capped(
      list(bag(ic.static_security).findings),
      6,
      (f) => `security: ${text(f.file)}:${text(f.line)} — ${text(f.reason)}`,
    ),
  ]
}

function contentLines(issues: unknown[]): string[] {
  return capped(issues, 12, (issue) => {
    const kind = text(issue.component_type)
    const where =
      kind === 'submission'
        ? 'Description on the upload form'
        : `${kind ? kind[0]!.toUpperCase() + kind.slice(1) : 'Skill'}${issue.name ? ` — ${text(issue.name)}` : ''} (${text(issue.file)})`
    const field = FIELD_LABEL[text(issue.field)] ?? text(issue.field)
    const code = CODE_LABEL[text(issue.code)] ?? text(issue.code).replace(/_/g, ' ')
    return `${where}: ${field} ${code}.${issue.hint ? ` ${text(issue.hint)}` : ''}`
  })
}

function llmLines(sub: FleaViewerSubmission | null): string[] {
  const llm = bag(sub?.llm_findings)
  return [
    ...capped(
      list(llm.findings),
      6,
      (f) => `[${text(f.severity)}] ${text(f.file)} — ${text(f.explanation)}`,
    ),
    ...capped(
      list(bag(llm.content_quality).issues),
      8,
      (i) => `${text(i.file)} — ${text(i.issue)}${i.hint ? ` Rewrite: ${text(i.hint)}` : ''}`,
    ),
  ]
}

function hasContentIssues(sub: FleaViewerSubmission | null): boolean {
  return (
    list(bag(bag(sub?.inline_checks).content).issues).length > 0 ||
    list(bag(bag(sub?.llm_findings).content_quality).issues).length > 0
  )
}

function failedGates(gates: unknown[]): string {
  const sec = gates.includes('security')
  const cq = gates.includes('content_quality')
  if (sec && cq) return 'the security check and the content-quality check'
  if (sec) return 'the security check'
  if (cq) return 'the content-quality check'
  return ''
}

interface Banner {
  tone: 'warn' | 'danger' | 'neutral'
  heading: string
  body: ReactNode
  lines: string[]
}

function banner(viewer: FleaViewer, sub: FleaViewerSubmission | null): Banner {
  const st = sub?.status ?? viewer.visibility_status
  const v = viewer.version_no ?? 0
  const editReview = viewer.visibility_status === 'approved'
  const keepsServing = `The previously approved version (v${v}) keeps serving to existing installers.`
  if (PENDING.includes(st)) {
    return v > 1
      ? {
          tone: 'neutral',
          heading: `Version ${v} under review`,
          body: `Your edit is being checked. The previously approved version (v${v - 1}) keeps serving to existing installers until v${v} passes review. This page refreshes when the verdict lands.`,
          lines: [],
        }
      : {
          tone: 'neutral',
          heading: 'Under review',
          body: 'Your submission is being checked. It is hidden from the Store and from everyone else until all checks pass. This page refreshes when the verdict lands, usually within a few seconds.',
          lines: [],
        }
  }
  if (st === 'blocked_inline') {
    return {
      tone: 'danger',
      heading: editReview
        ? 'Latest edit failed automated checks'
        : 'Quarantined — automated checks failed',
      body: editReview
        ? `Your latest edit failed at least one automated check. ${keepsServing} Fix the issues below and re-upload, or wait for an admin to resolve the quarantine.`
        : 'Your submission failed at least one automated check and has been quarantined. It is hidden from the Store and from every other user; nobody can install it. Fix the issues below and re-upload, or wait for an admin to resolve the quarantine.',
      lines: [
        ...inlineLines(sub, true),
        ...contentLines(list(bag(bag(sub?.inline_checks).content).issues)),
      ],
    }
  }
  if (st === 'blocked_llm') {
    const llm = bag(sub?.llm_findings)
    const gates = list(llm.blocked_by)
    const failed = failedGates(gates)
    const summary = text(llm.summary)
    const lines = [...(summary ? [summary] : []), ...llmLines(sub)]
    if (gates.includes('size'))
      return {
        tone: 'warn',
        heading: 'Too large to review in full',
        body: `The automated review could not read the whole submission, so an admin reviews it. The size itself needs no fix; you get a notification when the admin decides.${editReview ? ` ${keepsServing}` : ''}${failed ? ` It also failed ${failed}: fix that below and re-upload.` : ''}`,
        lines,
      }
    const what = failed
      ? `${editReview ? 'Your latest edit' : 'This submission'} failed ${failed}.`
      : `The reviewer flagged ${editReview ? 'your latest edit' : 'this submission'} for security risk and/or weak component descriptions.`
    return {
      tone: 'danger',
      heading: editReview ? 'Latest edit failed review' : 'Quarantined — review flagged issues',
      body: editReview
        ? `${what} ${keepsServing} Address the findings below and re-upload, or wait for an admin to resolve the quarantine.`
        : `${what} It is hidden from the Store and from every other user; nobody can install it. Address the findings below and re-upload, or wait for an admin to resolve the quarantine.`,
      lines,
    }
  }
  if (st === 'review_error') {
    const error = text(bag(sub?.llm_findings).error)
    return {
      tone: 'warn',
      heading: editReview ? 'Latest edit failed review' : 'Under review — security check errored',
      body: editReview
        ? `The security reviewer couldn't complete its check on your latest edit. ${keepsServing} No action needed from you — an admin will retry.`
        : "The security reviewer couldn't complete its check. The submission stays hidden until an admin retries. No action needed from you.",
      lines: [...(error ? [`Error: ${error}`] : []), ...inlineLines(sub, false)],
    }
  }
  if (st === 'overridden') {
    return {
      tone: 'neutral',
      heading: 'Admin override applied',
      body: 'This submission was force-published by an admin.',
      lines: sub?.override_reason ? [`Override reason: ${sub.override_reason}`] : [],
    }
  }
  const llm = bag(sub?.llm_findings)
  return {
    tone: 'warn',
    heading: 'Hidden',
    body: 'Not listed in the Store, and nobody can install it. Anyone who installed it earlier keeps working from the copy they already have.',
    lines: [
      ...inlineLines(sub, true),
      ...(text(llm.summary) ? [text(llm.summary)] : []),
      ...capped(
        list(llm.findings),
        6,
        (f) => `[${text(f.severity)}] ${text(f.file)} — ${text(f.explanation)}`,
      ),
    ],
  }
}

export function reviewPending(viewer: FleaViewer | null | undefined): boolean {
  const status = viewer?.submission?.status
  return status === 'pending_inline' || status === 'pending_llm'
}

export function quarantineNote(viewer: FleaViewer | null): ReactNode {
  if (!viewer || !(viewer.is_owner || viewer.is_admin)) return null
  const sub = viewer.submission ?? null
  const show =
    (viewer.visibility_status !== 'approved' && !viewer.own_private) ||
    (sub !== null && BLOCKED.includes(sub.status))
  if (!show) return null
  const b = banner(viewer, sub)
  const actions = [
    ...(hasContentIssues(sub) && viewer.is_owner
      ? [
          {
            label: 'Re-upload as new version',
            href: `/marketplace/flea/${encodeURIComponent(viewer.entity_id)}/edit`,
          },
        ]
      : []),
    ...(hasContentIssues(sub)
      ? [{ label: 'See submission examples', href: '/store/examples', target: '_blank' }]
      : []),
    ...(viewer.is_admin && sub
      ? [
          {
            label: 'Open submission detail',
            href: `/admin/store/submissions/${encodeURIComponent(sub.id)}`,
          },
        ]
      : []),
  ]
  return (
    <Note
      tone={b.tone}
      heading={b.heading}
      actions={actions.length > 0 ? actions : undefined}
      details={
        b.lines.length > 0
          ? {
              summary: 'Details',
              body: (
                <>
                  {b.lines.map((l) => (
                    <p key={l}>{l}</p>
                  ))}
                </>
              ),
            }
          : undefined
      }
    >
      {b.body}
    </Note>
  )
}
