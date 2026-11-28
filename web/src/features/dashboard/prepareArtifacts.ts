import { useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import { currentIdentity } from '../../api/identityChange'
import { prepareArtifactSettings } from '../../pageData'

const QUIET_WAIT_MS = 10_000
const SETTLE_MS = 300

export function usePrepareArtifacts(
  api: ApiClient,
  enabled: boolean,
  spaceReaderEnabled?: boolean,
) {
  const router = useRouter()
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!enabled) return
    let active = true
    let cancel = () => {}
    const prepare = () => {
      const identity = currentIdentity()
      if (!identity || document.visibilityState !== 'visible') return
      const connection = (navigator as Navigator & { connection?: { saveData?: boolean } })
        .connection
      if (connection?.saveData) return

      const route = router.routesById['/artifacts/']
      if (!route) return
      void router.loadRouteChunk(route)?.catch(() => {})
      const settings = prepareArtifactSettings(api, identity)
      void import('../artifacts-filters/firstPage')
        .then(async ({ prepareArtifactsFirstPage }) => {
          const artifacts =
            spaceReaderEnabled === undefined ? (await settings).artifacts : undefined
          const spaceReader =
            spaceReaderEnabled ?? (artifacts && artifacts.space_reader_enabled === true)
          if (active && spaceReader !== undefined)
            return prepareArtifactsFirstPage(queryClient, api, identity, spaceReader)
        })
        .catch(() => {})
    }

    let deadline = 0
    let stopWatching = () => {}
    const whenIdle = () => {
      const run = () => {
        if (!active) return
        if (queryClient.isFetching() > 0 && Date.now() < deadline) whenQuiet()
        else prepare()
      }
      if ('requestIdleCallback' in window) {
        const idle = window.requestIdleCallback(run)
        cancel = () => window.cancelIdleCallback(idle)
      } else {
        const timer = setTimeout(run, 0)
        cancel = () => clearTimeout(timer)
      }
    }
    const whenQuiet = () => {
      let pause: ReturnType<typeof setTimeout> | undefined
      const settle = () => {
        if (!active) return
        clearTimeout(pause)
        if (queryClient.isFetching() > 0) return
        pause = setTimeout(() => {
          stopWatching()
          whenIdle()
        }, SETTLE_MS)
      }
      const latest = setTimeout(
        () => {
          stopWatching()
          if (active) whenIdle()
        },
        Math.max(0, deadline - Date.now()),
      )
      const unsubscribe = queryClient.getQueryCache().subscribe(settle)
      stopWatching = () => {
        unsubscribe()
        clearTimeout(pause)
        clearTimeout(latest)
      }
      settle()
    }

    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => {
        deadline = Date.now() + QUIET_WAIT_MS
        whenQuiet()
      })
    })
    return () => {
      active = false
      cancelAnimationFrame(frame)
      stopWatching()
      cancel()
    }
  }, [api, enabled, queryClient, router, spaceReaderEnabled])
}
