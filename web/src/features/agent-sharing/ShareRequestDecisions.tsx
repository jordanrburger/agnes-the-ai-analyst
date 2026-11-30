import { useLocation, useRouteContext } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { toast } from '../../patterns/toast'
import { LoadFailed, Note, StateView } from '../../patterns'
import { adminAgentsApi } from '../admin-agents/api'
import type { ShareDecision } from '../admin-agents/types'
import { useAgentInventory, useShareRequests, type ShareRequestFilter } from './api'
import { RequestList } from './RequestList'
import {
  isTemplateRequest,
  requestId,
  type AnyRequest,
  type TemplateShareRequest,
} from './requests'
import { TemplateRequestReview } from './TemplateShareRequests'
import { useRequestReview } from './useRequestReview'

function setLinkHash(hash: string) {
  const { pathname, search } = window.location
  if (window.location.hash !== hash)
    window.history.replaceState(window.history.state, '', `${pathname}${search}${hash}`)
}

export interface ShareRequestDecisionsProps extends ShareRequestFilter {
  /** Called after a request was approved or declined (not on a failed save). */
  onDecided?: (requestId: string, decision: ShareDecision) => void
  emptyMessage?: string
  templates?: readonly TemplateShareRequest[] | null
  templatesFailed?: boolean
}

export function ShareRequestDecisions({
  agentId,
  requestedBy,
  onDecided,
  emptyMessage = 'Nothing is waiting for you.',
  templates = [],
  templatesFailed = false,
}: ShareRequestDecisionsProps) {
  const { api } = useRouteContext({ from: '__root__' })
  const client = useMemo(() => adminAgentsApi(api), [api])
  const { hash } = useLocation()
  const targetId = hash.startsWith('request-') ? hash.slice('request-'.length) : ''

  const inventory = useAgentInventory(client)
  const { requests } = useShareRequests(inventory.data?.rows, { agentId, requestedBy })
  const { openId, setOpenId, open, panel, dialogs } = useRequestReview({
    client,
    requests,
    onDecided,
  })
  const [templateOpenId, setTemplateOpenId] = useState<string | null>(null)
  const templateOpen = (templates ?? []).find((t) => t.id === templateOpenId) ?? null
  const items = useMemo<AnyRequest[]>(
    () => [...requests, ...(templates ?? []).map((template) => ({ template }))],
    [requests, templates],
  )
  const openItem = useCallback(
    (item: AnyRequest) => {
      if (isTemplateRequest(item)) {
        setOpenId(null)
        setTemplateOpenId(item.template.id)
      } else {
        setTemplateOpenId(null)
        setOpenId(item.request.request_id)
      }
    },
    [setOpenId],
  )

  const wasOpen = useRef(false)
  const shownId = openId ?? templateOpenId
  useEffect(() => {
    if (shownId) {
      wasOpen.current = true
      setLinkHash(`#request-${shownId}`)
    } else if (wasOpen.current) {
      wasOpen.current = false
      setLinkHash('')
    }
  }, [shownId])

  // A `#request-<id>` link opens that request's review once, when the list is
  // there; a request somebody already decided says so.
  const openedFor = useRef('')
  useEffect(() => {
    if (!targetId || !inventory.data || templates === null || openedFor.current === targetId) return
    const target = items.find((item) => requestId(item) === targetId)
    if (!target && inventory.data.pending_total === null) return
    openedFor.current = targetId
    if (target) openItem(target)
    else toast('That request was already decided or withdrawn.')
  }, [targetId, inventory.data, templates, items, openItem])

  // The open request left the list (decided elsewhere, withdrawn): close.
  useEffect(() => {
    if (openId && inventory.data && !open) setOpenId(null)
  }, [openId, inventory.data, open, setOpenId])
  useEffect(() => {
    if (templateOpenId && templates && !templateOpen) setTemplateOpenId(null)
  }, [templateOpenId, templates, templateOpen])

  const unreadable = inventory.data?.pending_total === null

  let body
  if (inventory.isPending) {
    body = <StateView state="loading" message="Loading requests…" />
  } else if (inventory.isError) {
    body = <LoadFailed what="the share requests" query={inventory} />
  } else if (unreadable) {
    body = (
      <Note
        tone="warn"
        id="adm-req-unreadable"
        actions={[{ label: 'Try again', onClick: () => void inventory.refetch() }]}
      >
        Agent share requests couldn’t be loaded, so they aren’t shown.
      </Note>
    )
  } else if (items.length === 0) {
    body = <StateView state="empty" message={emptyMessage} />
  } else {
    body = <RequestList items={items} openId={shownId} onOpen={openItem} />
  }

  return (
    <>
      {templatesFailed && (
        <Note tone="warn" id="adm-req-templates-unreadable">
          Template share requests couldn’t be loaded, so they aren’t shown. Reload to try again.
        </Note>
      )}
      {body}
      {dialogs}
      {panel}
      <TemplateRequestReview
        api={api}
        request={templateOpen}
        onClose={() => setTemplateOpenId(null)}
      />
    </>
  )
}
