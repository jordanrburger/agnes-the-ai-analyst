import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AppProgress = components['schemas']['AppProgressOut']
export type AppProgressOwner = components['schemas']['AppProgressOwnerOut']

/** An app's own progress for a report and month (its declared progress action), or null when it has none. */
export function useAppProgress(
  api: ApiClient,
  app: string | null | undefined,
  report: string | null | undefined,
  period: string | null | undefined,
) {
  const enabled = !!app && !!report && /^\d{4}-\d{2}$/.test(period ?? '')
  return useQuery({
    queryKey: ['app-progress', app, report, period],
    enabled,
    retry: false,
    staleTime: 60_000,
    queryFn: async (): Promise<AppProgress | null> => {
      try {
        return await unwrap(
          api.GET('/api/data-apps/{slug}/progress/{report}', {
            params: {
              path: { slug: app ?? '', report: report ?? '' },
              query: { period: period ?? '' },
            },
          }),
        )
      } catch {
        // An app that doesn't report progress, or can't right now, leaves the card on the flags' own counts.
        return null
      }
    },
  })
}

/** The person the app says owns this company's part of the report. */
export function ownerOf(
  progress: AppProgress | null | undefined,
  entity: string | null | undefined,
) {
  if (!progress || !entity) return null
  return progress.items?.find((item) => item.entity === entity)?.owner ?? null
}

/** A short, friendly nudge to the owner about a blocker: what's wrong in the agent's words, then the ask. */
export function chaseMessage(
  owner: AppProgressOwner,
  company: string,
  title: string,
  why: string,
): string {
  const first = owner.name.split(' ')[0] ?? owner.name
  const reason = why.trim() || `${title}.`
  return `Hi ${first}, ${company} is blocking the close. ${reason} Could you fix it at the source, or tell me who can?`
}
