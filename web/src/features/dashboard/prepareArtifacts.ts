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
    let preparedFor: string | null = null
    const prepare = (event: Event) => {
      if (!(event.target instanceof Element) || !event.target.closest('a[href="/artifacts"]'))
        return
      const identity = currentIdentity()
      if (!identity || identity === preparedFor || document.visibilityState !== 'visible') return
      const connection = (navigator as Navigator & { connection?: { saveData?: boolean } })
        .connection
      if (connection?.saveData) return
      const route = router.routesById['/artifacts/']
      if (!route) return
      preparedFor = identity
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
    document.addEventListener('pointerover', prepare)
    document.addEventListener('focusin', prepare)
    return () => {
      active = false
      document.removeEventListener('pointerover', prepare)
      document.removeEventListener('focusin', prepare)
    }
  }, [api, enabled, queryClient, router, spaceReaderEnabled])
}
