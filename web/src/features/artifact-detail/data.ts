import { formatTimestamp } from '../../patterns'
import { relativeAgo } from '../../patterns/moment'
import type { CodeReview, DataManifest, DataPanel, DataSettingsUpdate } from './api'

export type DataMode = 'none' | 'shared' | 'viewer'

export const DATA_MODES: readonly { value: DataMode; title: string; description: string }[] = [
  {
    value: 'none',
    title: 'No live data',
    description: 'The artifact shows only what is written in it.',
  },
  {
    value: 'shared',
    title: 'Same data for everyone',
    description:
      'Runs under a technical account an admin set up. Everyone who can open the artifact sees the same numbers.',
  },
  {
    value: 'viewer',
    title: 'Each reader sees their own',
    description:
      "Runs as the person reading, with their own access. Two readers may see different numbers. Only authors an Admin approved may choose this, and each version's code is security-checked before readers' data appears.",
  },
]

export const isDataMode = (value: string | null | undefined): value is DataMode =>
  value === 'none' || value === 'shared' || value === 'viewer'

export interface DataForm {
  mode: DataMode
  account: string
  cadence: number
  remote: boolean
}

export function dataForm(panel: DataPanel): DataForm {
  const settings = panel.settings
  return {
    mode: isDataMode(settings?.data_mode) ? settings.data_mode : 'none',
    account: settings?.data_identity_user_id ?? '',
    cadence: settings?.refresh_min_interval_s ?? 3600,
    remote: Boolean(settings?.remote_allowed),
  }
}

export function dataBody(form: DataForm, panel: DataPanel): DataSettingsUpdate {
  const body: DataSettingsUpdate = {
    data_mode: form.mode,
    refresh_min_interval_s: form.cadence,
  }
  if (panel.remote_tables_available) body.remote_allowed = form.remote
  if (form.mode === 'shared') {
    if ((panel.backing_accounts ?? []).length === 0)
      throw new Error(
        'No technical account is available yet — ask an admin to allow one for artifacts.',
      )
    if (!form.account) throw new Error('Choose the technical account the numbers are fetched with.')
    body.data_identity_user_id = form.account
  }
  return body
}

export function cadenceItems(panel: DataPanel, current: number) {
  const items = (panel.cadence_choices ?? []).map((c) => ({
    value: String(c.seconds),
    label: c.label,
  }))
  return items.some((i) => i.value === String(current))
    ? items
    : [...items, { value: String(current), label: `Every ${current} seconds (current)` }]
}

export function audienceHint(names: readonly string[] | undefined): string {
  if (names === undefined) return 'Pick the account the numbers are fetched with.'
  return names.length > 0
    ? `May serve readers in: ${names.join(', ')}`
    : 'This account may not serve any group yet.'
}

export function dataMeta(
  mode: DataMode,
  review: CodeReview | undefined,
  manifest?: DataManifest,
  now: Date = new Date(),
): string {
  if (mode === 'none') return 'No live data'
  if (mode === 'shared')
    return manifest ? `Same for everyone · ${freshness(manifest, now)}` : 'Same for everyone'
  if (!review?.applies) return 'Each reader sees their own'
  return `Each reader sees their own · ${review.data_released ? 'data released' : 'data held'}`
}

function freshness(manifest: DataManifest, now: Date): string {
  if (manifest.queries.some((q) => q.last_error)) return 'last refresh failed'
  const oldest = manifest.queries
    .flatMap((q) => (q.refreshed_at ? [q.refreshed_at] : []))
    .sort()
    .at(0)
  return oldest ? `refreshed ${relativeAgo(oldest, now)}` : 'not refreshed yet'
}

export interface StatusLine {
  text: string
  failed: boolean
}

export function dataStatus(manifest: DataManifest): StatusLine {
  if (manifest.mode === 'none')
    return { text: 'Live data is off for this artifact.', failed: false }
  if (manifest.mode === 'viewer')
    return { text: "Each reader's numbers are fetched when they open the artifact.", failed: false }
  const times = manifest.queries.flatMap((q) => (q.refreshed_at ? [q.refreshed_at] : []))
  const oldest = times.sort().at(0)
  const failed = manifest.queries.some((q) => q.last_error)
  const head = oldest
    ? `Data as of ${formatTimestamp(oldest)}`
    : 'Not refreshed yet — press Refresh now to fetch the first numbers.'
  const next = manifest.next_allowed_at
    ? ` · next refresh possible ${formatTimestamp(manifest.next_allowed_at)}`
    : manifest.can_refresh
      ? ' · a refresh is possible now'
      : ''
  return {
    text: `${head}${next}${failed ? ' · the last refresh of a query failed' : ''}`,
    failed,
  }
}

export function reviewHeadline(review: CodeReview): StatusLine {
  if (review.state === 'approved' && !review.author.approved)
    return {
      text: 'Held — the author of this version is not approved for per-reader data.',
      failed: true,
    }
  switch (review.state) {
    case 'approved':
      return { text: 'Approved — readers see their own data.', failed: false }
    case 'pending':
      return {
        text: "Checking this version — readers' data appears once the check passes.",
        failed: false,
      }
    case 'flagged':
      return {
        text: "Held — the check found a way this version's script could send readers' data off the page.",
        failed: true,
      }
    case 'needs_admin':
      return {
        text: `Held until an Admin approves this version.${
          review.automatic
            ? ''
            : ' This instance has no automatic check (no server-side model, or the check is switched off), so an Admin approves each version.'
        }`,
        failed: true,
      }
    case 'error':
      return { text: 'Held — the check could not finish. Re-run it.', failed: true }
    default:
      return { text: 'Not checked yet — it starts when readers open this version.', failed: false }
  }
}

export const mayRerun = (review: CodeReview, pageAdmin: boolean) =>
  pageAdmin || !review.state || review.state === 'none' || review.state === 'error'
