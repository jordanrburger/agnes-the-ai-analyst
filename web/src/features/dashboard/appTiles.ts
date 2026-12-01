import type { AppCandidate, TileData } from './api'

export const APPS_GROUP = 'Apps'

export const APP_RETRY_MS = 30_000

export const appSearchText = (a: AppCandidate) => [APPS_GROUP, a.app_name, a.label, a.description]

export const appWhyQuestion = (label: string, app: string) =>
  `Why is “${label}” from the “${app}” app at its current value? Compare it with the previous period.`

export const appHref = (slug: string) => `/apps/view/${encodeURIComponent(slug)}`

export const appTileKey = (app: string, metric: string) => ['home-dashboard', 'app', app, metric]

export const APP_UNAVAILABLE: Record<string, { title: string; message: string }> = {
  removed: {
    title: 'This number was removed',
    message: 'The app it came from was deleted.',
  },
  no_access: {
    title: 'You can’t see this number anymore',
    message: 'You can no longer open the app it comes from.',
  },
  app_off: {
    title: 'This number is off',
    message: 'The app’s owner turned off its agent access, or it isn’t synced.',
  },
  metric_gone: {
    title: 'This number was removed',
    message: 'The app no longer offers this number.',
  },
}

const STALE_REASONS: Record<string, string> = {
  app_waking: 'App starting',
  app_starting: 'App starting',
  app_not_running: 'App stopped',
  app_failed: 'App failed',
  app_error: 'App returned an error',
  app_not_deployed: 'App not deployed',
  app_unreachable: 'App didn’t answer',
  app_timed_out: 'App too slow',
  acting_identity_unavailable: 'Data account inactive',
  no_access: 'No access to its data',
  bad_answer: 'Not one number',
  read_failed: 'Couldn’t refresh',
}

export function staleLabel(value: TileData | undefined): string | undefined {
  if (!value?.stale) return undefined
  const kind = value.refusal?.kind
  return (typeof kind === 'string' && STALE_REASONS[kind]) || 'Out of date'
}
