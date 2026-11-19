import { useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import { currentIdentity } from '../../api/identityChange'
import { prepareArtifactSettings } from '../../pageData'

export function usePrepareArtifacts(api: ApiClient, enabled: boolean) {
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
      void Promise.all([
        import('../artifacts-filters/firstPage'),
        prepareArtifactSettings(api, identity),
      ])
        .then(([{ prepareArtifactsFirstPage }, page]) => {
          if (active && page.artifacts)
            return prepareArtifactsFirstPage(
              queryClient,
              api,
              identity,
              page.artifacts.space_reader_enabled === true,
            )
        })
        .catch(() => {})
    }

    let frame = requestAnimationFrame(() => {
      frame = requestAnimationFrame(() => {
        if ('requestIdleCallback' in window) {
          const idle = window.requestIdleCallback(prepare)
          cancel = () => window.cancelIdleCallback(idle)
        } else {
          const timer = setTimeout(prepare, 0)
          cancel = () => clearTimeout(timer)
        }
      })
    })
    return () => {
      active = false
      cancelAnimationFrame(frame)
      cancel()
    }
  }, [api, enabled, queryClient, router])
}
