import { useQuery } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { z } from 'zod'
import type { Nav } from '../bootstrap'

const VersionSchema = z.object({
  version: z.string(),
  deployed_at: z.string().nullable().optional(),
  channel: z.string().nullable().optional(),
  image_tag: z.string().nullable().optional(),
})

type Version = z.infer<typeof VersionSchema>

function age(deployedAt: string | null | undefined): string {
  const at = deployedAt ? Date.parse(deployedAt) : NaN
  if (Number.isNaN(at)) return ''
  const s = Math.floor((Date.now() - at) / 1000)
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export function buildLabel(v: Version): string {
  const [short = v.version] = v.version.split('+')
  const when = age(v.deployed_at)
  return (/^\d/.test(short) ? `v${short}` : short) + (when ? ` · updated ${when}` : '')
}

function useVersion(enabled: boolean) {
  const { api } = useRouteContext({ from: '__root__' })
  return useQuery({
    queryKey: ['api', 'version'],
    enabled,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const { data } = await api.GET('/api/version', { signal })
      const parsed = VersionSchema.safeParse(data)
      return parsed.success ? parsed.data : null
    },
  })
}

export function RailFooter({ nav }: { nav: Nav }) {
  const showBuild = nav.user.admin
  const { data: version } = useVersion(showBuild)
  const footer = nav.footer
  return (
    <footer className="site-footer rail-help-foot">
      <p className="site-footer__line">
        <span className="site-footer__brand">{nav.brand.name}</span>
        {showBuild && version ? (
          <a
            className="site-footer__build"
            href="/whats-new"
            data-agnes-build=""
            data-agnes-build-plain=""
            title={`version ${version.version}\nchannel ${version.channel ?? ''}\nimage tag ${version.image_tag ?? ''}\ndeployed ${version.deployed_at ?? ''}`}
          >
            {buildLabel(version)}
          </a>
        ) : null}
        {footer?.copyright ? (
          <span className="site-footer__deploy">Deployed by {footer.copyright}</span>
        ) : null}
        <span className="site-footer__privacy">
          {footer?.privacy_url ? (
            <a href={footer.privacy_url} target="_blank" rel="noopener">
              Privacy
            </a>
          ) : (
            <a href="/privacy" data-open-modal="privacy-modal">
              Privacy
            </a>
          )}
        </span>
      </p>
    </footer>
  )
}
