import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { pluralize } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

export type ReportTargetType = components['schemas']['ReportIn']['target_type']
export type ReportIntent = components['schemas']['ReportIn']['intent']
export type ReportRoute = components['schemas']['ReportRouteOut']
export type ReportResult = components['schemas']['ReportOut']
export type OpenReport = components['schemas']['OpenReport']

export const INTENT_WORDS: Record<ReportIntent, string> = {
  wrong: 'Says it is wrong',
  undecided: 'Asks for a decision',
  define: 'Asks for a definition',
}

export interface ReportTarget {
  type: ReportTargetType
  id: string
  name: string
  hide?: readonly ReportIntent[]
}

export const SELF_OWNED_ROLE = 'nobody else owns it'

export const ALL_INTENTS: readonly ReportIntent[] = ['wrong', 'undecided', 'define']

export interface IntentChoice {
  value: ReportIntent
  title: string
  description: string
  label: string
  placeholder: string
}

export function intentChoices(type: ReportTargetType): IntentChoice[] {
  const memory = type === 'memory_item'
  return [
    {
      value: 'wrong',
      title: 'This is wrong',
      description: memory
        ? `${currentBrand().full} remembers something that isn’t true or no longer applies.`
        : 'The meaning, number or wording is wrong or out of date.',
      label: 'What’s wrong?',
      placeholder: 'e.g. The total doesn’t match the board pack',
    },
    {
      value: 'undecided',
      title: 'Nobody has decided this',
      description: 'People disagree or guess. It becomes a decision request.',
      label: 'What should be decided?',
      placeholder: 'e.g. Do bookings include multi-year prepaid amounts?',
    },
    {
      value: 'define',
      title: 'We need this defined',
      description:
        type === 'certified_query'
          ? 'Ask for this ready answer to be checked and certified.'
          : 'Ask for a metric, a term or a ready answer, or for this one to be approved.',
      label: 'What needs defining?',
      placeholder: 'e.g. We need a definition for Gross Margin',
    },
  ]
}

export function joinNames(names: readonly string[]): string {
  if (names.length <= 2) return names.join(' and ')
  const rest = names.length - 2
  return `${names.slice(0, 2).join(', ')} and ${pluralize(rest, 'other')}`
}

export function reportErrorText(error: unknown): string {
  const detail = (error as { detail?: unknown } | null)?.detail
  const code =
    detail && typeof detail === 'object'
      ? String(
          (detail as { error?: unknown; code?: unknown }).error ??
            (detail as { code?: unknown }).code ??
            '',
        )
      : ''
  const known: Record<string, string> = {
    report_limit:
      'You have sent the most reports about memory items allowed for today. Try again tomorrow.',
    report_rate_limited: 'You have sent a lot of reports this hour. Try again later.',
    rate_limited: 'You have asked for a lot of decisions this minute. Try again shortly.',
    target_not_found: 'This item is gone, or you can no longer see it.',
    needs_area: 'Choose the domain this belongs to.',
  }
  return known[code] ?? 'The report could not be sent. Try again.'
}

export function reportsApi(api: ApiClient) {
  return {
    route: (
      target: ReportTarget,
      intent: ReportIntent,
      areaId: string | null,
    ): Promise<ReportRoute> =>
      unwrap(
        api.GET('/api/knowledge/reports/route', {
          params: {
            query: {
              target_type: target.type,
              target_id: target.id,
              intent,
              ...(areaId ? { area_id: areaId } : {}),
            },
          },
        }),
      ),
    open: async (target: ReportTarget): Promise<OpenReport[]> =>
      (
        await unwrap(
          api.GET('/api/knowledge/reports/open', {
            params: { query: { target_type: target.type, target_id: target.id } },
          }),
        )
      ).reports,
    resolve: (reportId: string) =>
      unwrap(
        api.POST('/api/knowledge/reports/{report_id}/resolution', {
          params: { path: { report_id: reportId } },
        }),
      ),
    send: (
      target: ReportTarget,
      intent: ReportIntent,
      note: string,
      areaId: string | null,
    ): Promise<ReportResult> =>
      unwrap(
        api.POST('/api/knowledge/reports', {
          body: {
            target_type: target.type,
            target_id: target.id,
            intent,
            note,
            ...(areaId ? { area_id: areaId } : {}),
          },
        }),
      ),
  }
}
