import { useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import { currentIdentity } from '../../api/identityChange'
import { prepareArtifactSettings } from '../../pageData'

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
  }, [api, enabled, queryClient, router, spaceReaderEnabled])
}
