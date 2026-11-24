import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { dataAppViewApi, grantFailure, type GrantFailure } from './api'
import { RENEW_AFTER_MS, RENEW_RETRY_MS } from './model'

export type GrantState = 'granting' | 'ready' | GrantFailure

export function usePreviewGrant(api: ApiClient, slug: string, enabled: boolean, attempt: number) {
  const client = useMemo(() => dataAppViewApi(api), [api])
  const [state, setState] = useState<GrantState>('granting')

  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const renew = () => {
      client.previewGrant(slug).then(
        () => {
          if (!cancelled) timer = setTimeout(renew, RENEW_AFTER_MS)
        },
        () => {
          if (!cancelled) timer = setTimeout(renew, RENEW_RETRY_MS)
        },
      )
    }
    setState('granting')
    client.previewGrant(slug).then(
      () => {
        if (cancelled) return
        setState('ready')
        timer = setTimeout(renew, RENEW_AFTER_MS)
      },
      (error: unknown) => {
        if (!cancelled) setState(grantFailure(error))
      },
    )
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [client, slug, enabled, attempt])

  return state
}
