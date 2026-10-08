import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { useAppToast } from '../../components/Toaster'
import { adminAgentsApi } from '../../features/admin-agents/api'
import { useAgentInventory, useShareRequests } from '../../features/agent-sharing/api'
import { shareRequestsOldestFirst } from '../../features/agent-sharing/requests'
import { useRequestReview } from '../../features/agent-sharing/useRequestReview'
import { CHANGED, OPEN, asOpenDetail, type OpenDetail } from './events'

/** The Requests tab's review panel, opened from the Access page. Nothing is
    fetched until the first open, so Access pays nothing for a drawer an admin
    never opens. */
export function ShareRequestReviewIsland({ mount, api }: { mount: HTMLElement; api: ApiClient }) {
  const [wanted, setWanted] = useState<Wanted | null>(null)

  useEffect(() => {
    let n = 0
    const onOpen = (e: Event) => {
      const detail = asOpenDetail((e as CustomEvent).detail)
      if (detail) setWanted({ ...detail, n: (n += 1) })
    }
    document.addEventListener(OPEN, onOpen)
    // The host's Review links stay plain links until this is set, so a page
    // whose island bundle failed to load still gets to the request.
    mount.dataset.ready = '1'
    return () => {
      document.removeEventListener(OPEN, onOpen)
      delete mount.dataset.ready
    }
  }, [mount])

  return wanted ? <Review api={api} wanted={wanted} /> : null
}

type Wanted = OpenDetail & { n: number }

const changed = () => document.dispatchEvent(new CustomEvent(CHANGED))

const GONE = 'That request was already decided or withdrawn.'

/** What became of a request that is no longer waiting, in the words the
    admin needs: who decided it, or that the owner took it back. */
async function outcomeOf(api: ApiClient, wanted: Wanted): Promise<string> {
  if (!wanted.agentId) return GONE
  try {
    const { data } = await api.GET('/api/admin/share-requests', {
      params: { query: { resource_type: 'agent', resource_id: wanted.agentId, limit: 500 } },
    })
    const req = data?.data.find((r) => r.id === wanted.requestId)
    const who = req?.decided_by_email || 'another admin'
    if (req?.status === 'approved') return `Already approved by ${who}.`
    if (req?.status === 'rejected') return `Already declined by ${who}.`
    if (req?.status === 'withdrawn') return 'The owner withdrew this request.'
  } catch {
    /* the generic sentence is still true */
  }
  return GONE
}

function Review({ api, wanted }: { api: ApiClient; wanted: Wanted }) {
  const client = useMemo(() => adminAgentsApi(api), [api])
  const toast = useAppToast()
  const inventory = useAgentInventory(client)
  const { requests } = useShareRequests(inventory.data?.rows, {})
  const { openId, setOpenId, open, panel, dialogs } = useRequestReview({
    client,
    requests,
    onDecided: changed,
    advance: false,
  })

  // Every open waits for a fresh read of the queue before it shows anything:
  // Access may be minutes old, and the request may have been decided in
  // another tab since. Opening from the cached list first would show a
  // request that then vanished without a word.
  const refetch = useRef(inventory.refetch)
  refetch.current = inventory.refetch
  useEffect(() => {
    let live = true
    void refetch.current().then((res) => {
      if (!live) return
      // `pending_total: null` is the inventory saying it could not read the
      // queue (the rows then carry no requests at all), not that it is empty.
      if (res.isError || res.data?.pending_total === null) {
        toast('Couldn’t load the request. Try again.', 'error')
        return
      }
      const rows = res.data?.rows ?? []
      if (shareRequestsOldestFirst(rows).some((r) => r.request.request_id === wanted.requestId)) {
        setOpenId(wanted.requestId)
        return
      }
      void outcomeOf(api, wanted).then((message) => {
        if (!live) return
        toast(message)
        changed()
      })
    })
    return () => {
      live = false
    }
  }, [api, wanted, setOpenId, toast])

  // The open request left the queue (decided elsewhere, withdrawn): close,
  // and let Access catch up. Same rule as the Requests tab.
  useEffect(() => {
    if (openId && inventory.data && !open) {
      setOpenId(null)
      changed()
    }
  }, [openId, inventory.data, open, setOpenId])

  return (
    <>
      {dialogs}
      {panel}
    </>
  )
}
