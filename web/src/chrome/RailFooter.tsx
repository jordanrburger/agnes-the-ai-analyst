import { useQuery } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { z } from 'zod'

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

function useVersion() {
  const { api } = useRouteContext({ from: '__root__' })
  return useQuery({
    queryKey: ['api', 'version'],
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const { data } = await api.GET('/api/version', { signal })
      const parsed = VersionSchema.safeParse(data)
      return parsed.success ? parsed.data : null
    },
  })
}

export function RailFooter() {
  const { data: version } = useVersion()
  if (!version) return null
  return (
    <footer className="site-footer rail-help-foot">
      <p className="site-footer__line">
        <a
          className="site-footer__build"
          href="/whats-new"
          data-agnes-build=""
          data-agnes-build-plain=""
          title={`version ${version.version}\nchannel ${version.channel ?? ''}\nimage tag ${version.image_tag ?? ''}\ndeployed ${version.deployed_at ?? ''}`}
        >
          {buildLabel(version)}
        </a>
      </p>
    </footer>
  )
}
