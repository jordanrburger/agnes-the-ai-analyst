import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { NoteAction } from '../../patterns'
import type { RunCardItem } from '../agent-conversation/runCardModel'
import { myConnectionsApi } from '../my-connections/api'
import { failureText } from '../user-memory/format'
import { agentFixApi, applyFix } from './actions'
import { approvalTarget, connectionSource, FIX_LABELS, type AgentFix } from './model'

const SIGN_IN_VERB = /^(Reconnect|Connect)\s+/

export function cardFix(item: RunCardItem, oauthSources: ReadonlySet<string>): AgentFix | null {
  const fix = item.error?.fix
  if (!fix?.href) return null
  const base = {
    scheduleId: item.schedule_id ?? undefined,
    href: fix.href,
    title: fix.reason ?? fix.label,
  }
  const approval = approvalTarget(fix.href)
  if (approval) return { ...base, kind: 'allow_tool', label: FIX_LABELS.allow_tool, ...approval }
  const sourceId = connectionSource(fix.href)
  if (sourceId && oauthSources.has(sourceId))
    return {
      ...base,
      kind: 'sign_in',
      label: FIX_LABELS.sign_in,
      sourceId,
      sourceName: fix.label.replace(SIGN_IN_VERB, ''),
    }
  return null
}

const BUSY = { allow_tool: 'Allowing…', sign_in: 'Signing in…' } as const

export interface CardFix {
  action: NoteAction | null
  note: string | null
}

function goTo(href: string) {
  const target = window.top ?? window
  target.location.assign(href)
}

export function useCardFix(api: ApiClient | undefined, item: RunCardItem): CardFix {
  const sourceId = connectionSource(item.error?.fix?.href)
  const [oauth, setOauth] = useState<ReadonlySet<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  useEffect(() => {
    if (!api || !sourceId) return
    let live = true
    myConnectionsApi(api)
      .list({})
      .then((out) => {
        if (!live) return
        const hit = out.sources.find((source) => source.id === sourceId)
        if (hit?.auth_kind === 'oauth') setOauth(new Set([sourceId]))
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [api, sourceId])
  const fix = api ? cardFix(item, oauth) : null
  if (!api || !fix || done || (fix.kind !== 'allow_tool' && fix.kind !== 'sign_in'))
    return { action: null, note }
  const kind = fix.kind
  const run = () => {
    if (busy) return
    setBusy(true)
    setNote(null)
    applyFix(fix, { client: agentFixApi(api) })
      .then((outcome) => {
        if (outcome.resolved) {
          setDone(true)
          setNote(
            kind === 'allow_tool'
              ? `${outcome.message ?? 'Allowed'}. Run it again when you are ready.`
              : `${outcome.message ?? 'Signed in'}. Run it again when you are ready.`,
          )
        } else if (outcome.follow) goTo(outcome.follow)
      })
      .catch((error: unknown) => setNote(failureText(error)))
      .finally(() => setBusy(false))
  }
  return { action: { label: busy ? BUSY[kind] : fix.label, onClick: run }, note }
}
