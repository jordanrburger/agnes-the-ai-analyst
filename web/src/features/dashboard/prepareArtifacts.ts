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
    let prepared: {
      identity: string
      settings: ReturnType<typeof prepareArtifactSettings>
      firstPage: boolean
    } | null = null
    const prepare = (event: Event) => {
      const link =
        event.target instanceof Element ? event.target.closest<HTMLAnchorElement>('a[href]') : null
      if (
        !link ||
        link.origin !== window.location.origin ||
        link.pathname !== '/artifacts' ||
        (link.target && link.target !== '_self') ||
        link.hasAttribute('download')
      )
        return
      const identity = currentIdentity()
      if (!identity || document.visibilityState !== 'visible') return
      const connection = (navigator as Navigator & { connection?: { saveData?: boolean } })
        .connection
      if (connection?.saveData) return
      const route = router.routesById['/artifacts/']
      if (!route) return
      if (prepared?.identity !== identity) {
        void router.loadRouteChunk(route)?.catch(() => {})
        prepared = { identity, settings: prepareArtifactSettings(api, identity), firstPage: false }
      }
      if (prepared.firstPage || (link.search && link.search !== '?view=all')) return
      prepared.firstPage = true
      const { settings } = prepared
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
