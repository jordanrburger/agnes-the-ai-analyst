import { useEffect, useRef, useState, type RefObject } from 'react'
import { flashToast, toast } from '../../patterns/toast'
import type { Created, MarkdownPayload, SkillBuilderApi, Verdict } from './api'
import { checkRows, emptyCheck, notesIn, type CheckResult } from './check'
import {
  canPublish,
  fillFromManifest,
  listWords,
  publisherKind,
  type Access,
  type Draft,
  type Subject,
} from './model'
import {
  failureText,
  headline,
  problemsFrom,
  problemsFromFieldIssues,
  type Problem,
  type Problems,
} from './problems'
import { TYPES, type BuilderType, type Home } from './types'
import type { Editing, Saved } from './useSkillBuilder'
import { pluralize } from '../../patterns/pluralize'

export type BannerKind = 'ok' | 'err' | 'pending'

export interface Banner {
  kind: BannerKind
  title: string
  hint: string
  entityId: string
}

export type Busy = 'check' | 'save' | 'precheck' | null

const POLL_MS = 4000
const POLL_LIMIT = 75

interface Latest {
  type: BuilderType | null
  draft: Draft
  bundle: File | null
}

export interface SaveFlowOptions {
  client: SkillBuilderApi
  isAdmin: boolean
  home: Home
  pluginsNext: boolean
  guardrailsEnabled: boolean
  llmReviewReady: boolean
  latest: RefObject<Latest>
  subject: Subject | null
  editing: Editing | null
  setProblems: (problems: Problems | null) => void
  setCheck: (check: CheckResult | null) => void
  setReviewing: (value: boolean) => void
  setJustSaved: (value: Saved | null) => void
  applyDraft: (draft: Draft) => void
  discardStored: (type: BuilderType) => void
}

export const libraryHref = (id: string) => `/library?new=${encodeURIComponent(id)}`

function verdictRows(verdict: Verdict | null | undefined): Problem[] {
  const row = (text: string): Problem => ({ field: null, text, detail: text })
  const findings = verdict?.findings ?? []
  const quality = verdict?.content_quality?.issues ?? []
  let rows: Problem[] = []
  if (findings.length)
    rows = findings.map((finding) =>
      row([finding.explanation, finding.fix_hint].filter(Boolean).join(' — ')),
    )
  else if (quality.length)
    rows = quality.map((issue) => {
      if (typeof issue === 'string') return row(issue)
      if (issue && typeof issue === 'object') {
        const text = Reflect.get(issue, 'issue') ?? Reflect.get(issue, 'hint')
        return row(typeof text === 'string' ? text : JSON.stringify(issue))
      }
      return row(String(issue))
    })
  else if (verdict?.summary) rows = [row(verdict.summary)]
  rows = rows.filter((problem) => problem.text)
  return rows.length ? rows : [row('The automated reviewer did not pass this content.')]
}

export function useSaveFlow(options: SaveFlowOptions) {
  const [busy, setBusy] = useState<Busy>(null)
  const [banner, setBanner] = useState<Banner | null>(null)
  const poll = useRef<number | null>(null)
  const opts = useRef(options)
  opts.current = options

  const stopPolling = () => {
    if (poll.current !== null) window.clearInterval(poll.current)
    poll.current = null
  }
  useEffect(() => stopPolling, [])

  const focusAlert = () =>
    window.requestAnimationFrame(() => document.getElementById('skb-problems')?.focus())

  const markdownBody = (type: BuilderType, draft: Draft, access: Access): MarkdownPayload => ({
    type: type === 'agent' ? 'agent' : 'skill',
    name: draft.name.trim(),
    description: draft.description.trim(),
    category: draft.category || null,
    skill_md: draft.body,
    publisher_kind: publisherKind(access, opts.current.isAdmin),
    ...(type === 'skill' ? { what_it_does: draft.what_it_does, try_asking: draft.try_asking } : {}),
  })

  const componentsBody = (draft: Draft, access: Access) => ({
    name: draft.name.trim(),
    description: draft.description.trim(),
    category: draft.category || null,
    components: draft.components.map((component) => component.id),
    publisher_kind: publisherKind(access, opts.current.isAdmin),
  })

  const bundleFields = (
    draft: Draft,
    file: File,
    access?: Access,
  ): Record<string, string | File> => ({
    file,
    type: 'plugin',
    publisher_kind: publisherKind(access ?? draft.access, opts.current.isAdmin),
    name: draft.name.trim(),
    ...(draft.description.trim() ? { description: draft.description.trim() } : {}),
    ...(draft.category ? { category: draft.category } : {}),
    ...(access ? { access } : {}),
  })

  async function runCheck() {
    const { subject, client, setCheck, setProblems, applyDraft } = opts.current
    if (busy || !subject || !canPublish(subject)) return
    const { type, draft, bundle } = subject
    const config = TYPES[type]
    setBusy('check')
    try {
      let result: CheckResult
      let filled: string[] = []
      if (config.source === 'bundle') {
        const preview =
          draft.plugin_source === 'library' || !bundle
            ? await client.checkComponents(componentsBody(draft, draft.access))
            : await client.checkBundle(bundleFields(draft, bundle))
        const fill = fillFromManifest(draft, preview)
        if (fill.filled.length) applyDraft(fill.draft)
        filled = fill.filled
        result = {
          ...emptyCheck(),
          components: preview.components ?? [],
          fields: preview.field_issues ?? [],
        }
      } else {
        const run = await client.checkMarkdown(markdownBody(type, draft, draft.access))
        result = { ...emptyCheck(), lint: run.lint ?? null, inline: run.inline ?? null }
      }
      setCheck(result)
      setProblems(
        result.fields.length
          ? {
              lead: 'Won’t save yet',
              list: problemsFromFieldIssues(result.fields),
              advisory: false,
            }
          : null,
      )
      const notes = notesIn(checkRows(result, String))
      const pre = filled.length ? `Filled in ${listWords(filled)} from the bundle. ` : ''
      const text = notes
        ? `${pre}Checked — ${pluralize(notes, 'note')} in the panel.`
        : `${pre}Checked — no findings.`
      if (notes) toast.info(text)
      else toast.success(text)
    } catch (error) {
      if (config.source === 'bundle') {
        setCheck({
          ...emptyCheck(),
          components: [{ type: 'bundle', name: '', ok: false, issues: [failureText(error)] }],
        })
        toast.error('Bundle rejected — see the check panel.', { timeout: 8000 })
      } else {
        toast.warning(`Advisory check unavailable (${failureText(error)}) — you can still save.`, {
          timeout: 8000,
        })
      }
    } finally {
      setBusy(null)
    }
  }

  async function shareAfterSave(id: string, draft: Draft): Promise<string | null> {
    const ids = draft.share_groups.map((group) => group.id)
    if (!ids.length) return null
    try {
      await opts.current.client.share(id, ids)
      return null
    } catch (error) {
      return failureText(error) || 'sharing failed'
    }
  }

  const shareFailed = (type: BuilderType, message: string): Problems => ({
    lead: 'Saved, but not shared',
    advisory: true,
    list: [
      `The ${TYPES[type].label.toLowerCase()} was saved. Sharing it failed: ${message}`,
      'Open it from the Library and share it from there.',
    ].map((text) => ({ field: null, text, detail: text })),
  })

  function flashFor(created: Created, access: Access, name: string) {
    const { pluginsNext, llmReviewReady } = opts.current
    const agent = created.type === 'agent'
    const text = !pluginsNext
      ? access === 'everyone'
        ? `“${name}” saved — ${llmReviewReady ? 'publishing to everyone once the automated review passes.' : 'waiting for an admin to review it. No automated review runs on this instance.'}`
        : `“${name}” saved to your Library.`
      : access === 'everyone'
        ? `“${name}” saved — ${llmReviewReady ? 'publishing to everyone once the automated review passes' : 'waiting for an admin to review it'}${agent ? '.' : '. It turns on for you then.'}`
        : `“${name}” saved${agent ? '.' : ', and on for you.'}`
    flashToast(text, 'success')
  }

  function fail(error: unknown, bundle: boolean) {
    opts.current.setProblems({
      lead: 'Couldn’t save',
      list: problemsFrom(error, bundle),
      advisory: false,
    })
    setBusy(null)
    focusAlert()
  }

  function showReview(created: Created, access: Access, reviewType: BuilderType) {
    const { pluginsNext, guardrailsEnabled, llmReviewReady, home, client } = opts.current
    const label = TYPES[reviewType].label.toLowerCase()
    const forYou = pluginsNext && reviewType !== 'agent'
    const entityId = created.id
    opts.current.setReviewing(true)

    const settle = (kind: BannerKind, filed: boolean) => {
      const now = opts.current
      if (kind === 'ok' || filed) {
        now.discardStored(reviewType)
        now.setReviewing(false)
        if (now.latest.current.type !== reviewType) return
        now.setJustSaved({ id: entityId, label })
        return
      }
      if (kind === 'err') now.setReviewing(false)
    }
    const show = (kind: BannerKind, title: string, hint: string, filed = false) => {
      setBanner({ kind, title, hint, entityId })
      settle(kind, filed)
    }

    if (access !== 'everyone') {
      show(
        'ok',
        forYou
          ? 'Saved, and on for you.'
          : pluginsNext
            ? 'Saved to your Plugins.'
            : 'Saved to your private Library.',
        pluginsNext
          ? `${forYou ? 'Your chats can use it now. ' : ''}Only you can use it; this instance’s administrators can see it.`
          : 'Only you can install it. This instance’s administrators can see it.',
      )
      return
    }
    if (!guardrailsEnabled) {
      show(
        'ok',
        forYou ? 'Published, and on for you.' : 'Published immediately.',
        `Content guardrails are disabled on this instance — the ${label} is live${forYou ? ' and your chats can use it now.' : '.'}`,
      )
      return
    }
    if (!llmReviewReady) {
      show(
        'pending',
        'Saved — waiting for admin review.',
        `No LLM provider is configured, so the ${label} sits in the admin queue. An admin can approve it manually or configure an API key.${forYou ? ' It turns on for you once it is approved.' : ''}`,
        true,
      )
      return
    }
    setBanner({
      kind: 'pending',
      title: `Your ${label} is under review.`,
      hint: `The automated guardrail is checking the content. This usually takes less than a minute.${forYou ? ' It turns on for you as soon as it passes.' : ''}`,
      entityId,
    })
    let count = 0
    const tick = () => {
      client
        .status(entityId)
        .then((data) => {
          if (poll.current === null) return
          const visibility = data.visibility_status ?? ''
          const status = data.submission?.status ?? ''
          if (visibility === 'approved' || status === 'approved') {
            stopPolling()
            show(
              'ok',
              forYou ? 'Published, and on for you.' : 'Published! Your skill is live.',
              data.hint ||
                `The review passed — your ${pluginsNext ? label : 'skill'} is now visible to everyone in the organization${forYou ? ' and your chats can use it.' : '.'}`,
            )
          } else if (
            status === 'blocked_llm' ||
            status === 'blocked_inline' ||
            visibility === 'quarantined'
          ) {
            stopPolling()
            const hint =
              data.hint || 'The review did not pass. Edit the skill and try saving again.'
            show(
              'err',
              'Review did not pass.',
              data.submission?.summary ? `${data.submission.summary} — ${hint}` : hint,
            )
          } else if (status === 'review_error') {
            stopPolling()
            show(
              'err',
              'Automated review errored.',
              data.hint || 'Ask an admin to retry from the admin queue.',
            )
          }
        })
        .catch(() => undefined)
      count += 1
      if (count > POLL_LIMIT) {
        stopPolling()
        show(
          'pending',
          'Still under review.',
          `This is taking longer than usual. Track the outcome in ${pluginsNext ? home.label : 'the Library'} or contact your admin.`,
          true,
        )
      }
    }
    stopPolling()
    poll.current = window.setInterval(tick, POLL_MS)
    tick()
  }

  async function commitMarkdown(
    type: BuilderType,
    draft: Draft,
    access: Access,
    token: string | null,
  ) {
    setBusy('save')
    try {
      const created = await opts.current.client.createMarkdown({
        ...markdownBody(type, draft, access),
        access,
        ...(token ? { precheck_verdict_token: token } : {}),
      })
      const shareError = await shareAfterSave(created.id, draft)
      if (shareError) opts.current.setProblems(shareFailed(type, shareError))
      setBusy(null)
      showReview(created, access, type)
    } catch (error) {
      fail(error, false)
    }
  }

  async function save() {
    const { subject, editing, client, setProblems, llmReviewReady } = opts.current
    if (busy || !subject || !canPublish(subject)) return
    const { type, draft, bundle } = subject
    setProblems(null)
    const name = draft.name.trim()
    const access: Access = draft.access === 'everyone' ? 'everyone' : 'private'

    if (editing) {
      setBusy('save')
      try {
        const updated = await client.updateMarkdown(editing.id, {
          name,
          description: draft.description.trim(),
          category: draft.category || null,
          skill_md: draft.body,
          what_it_does: editing.type === 'skill' ? draft.what_it_does : null,
          try_asking: editing.type === 'skill' ? draft.try_asking : null,
        })
        flashToast(
          updated.visibility_status === 'pending'
            ? `${TYPES[editing.type].label} saved — the new version is with the automated review.`
            : `${TYPES[editing.type].label} saved.`,
          'success',
        )
        window.location.assign(libraryHref(editing.id))
      } catch (error) {
        fail(error, false)
      }
      return
    }

    if (TYPES[type].source === 'bundle') {
      setBusy('save')
      try {
        const created =
          draft.plugin_source === 'library' || !bundle
            ? await client.createComponents({ ...componentsBody(draft, access), access })
            : await client.createBundle(bundleFields(draft, bundle, access))
        const shareError = await shareAfterSave(created.id, draft)
        opts.current.discardStored(type)
        if (shareError) {
          setProblems(shareFailed(type, shareError))
          opts.current.setJustSaved({ id: created.id, label: TYPES[type].label.toLowerCase() })
          setBusy(null)
          return
        }
        flashFor(created, access, name)
        window.location.assign(libraryHref(created.id))
      } catch (error) {
        fail(error, true)
      }
      return
    }

    if (!llmReviewReady || access !== 'everyone') {
      await commitMarkdown(type, draft, access, null)
      return
    }
    setBusy('precheck')
    let token: string | null
    try {
      const run = await client.precheckMarkdown(markdownBody(type, draft, access))
      const gates = run.llm_findings?.blocked_by ?? []
      const sizeOnly = gates.length > 0 && gates.every((gate) => gate === 'size')
      if (run.guardrails_active && !run.llm_safe && !run.llm_error && !sizeOnly) {
        setProblems({
          lead: 'AI review did not pass',
          list: verdictRows(run.llm_findings),
          advisory: false,
        })
        setBusy(null)
        focusAlert()
        return
      }
      token = run.verdict_token ?? null
    } catch {
      token = null
    }
    await commitMarkdown(type, draft, access, token)
  }

  function revise() {
    setBanner(null)
    window.requestAnimationFrame(() => document.getElementById('skb-field-description')?.focus())
  }

  return {
    busy,
    banner,
    runCheck,
    save,
    revise,
    stopPolling,
    clearBanner: () => setBanner(null),
    headline,
  }
}

export type SaveFlow = ReturnType<typeof useSaveFlow>
