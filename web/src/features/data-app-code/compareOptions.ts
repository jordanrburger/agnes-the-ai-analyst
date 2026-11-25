import { formatAbsolute } from '../../patterns/timeFormat'
import type { DataAppDeployment } from '../data-app-detail/api'

export type Viewing =
  | { kind: 'mine' }
  | { kind: 'draft'; slug: string; who: string }
  | { kind: 'live' }
  | { kind: 'main' }

export interface CompareOption {
  key: string
  label: string
  ref: string
}

export interface DraftRef {
  slug: string
  who: string
  mine: boolean
}

export interface CompareContext {
  drafts: DraftRef[]
  deployments: DataAppDeployment[]
  behind: boolean
  mainAhead: boolean
  onDraft: boolean
  liveDeployed?: boolean
}

export const DEFAULT_COMPARE: CompareOption = {
  key: 'start',
  label: 'Where the draft started',
  ref: '',
}

function deployedTime(deployment: DataAppDeployment): number {
  return new Date(deployment.finished_at ?? deployment.started_at ?? 0).getTime()
}

export function deployedOptions(deployments: DataAppDeployment[]): CompareOption[] {
  return deployments
    .filter(
      (deployment) =>
        deployment.mode === 'prod' &&
        (deployment.state === 'succeeded' || deployment.state === 'superseded'),
    )
    .sort((a, b) => deployedTime(b) - deployedTime(a))
    .map((deployment) => ({
      key: `deployment:${deployment.id}`,
      label: `Deployed ${formatAbsolute(deployment.finished_at ?? deployment.started_at)} (${deployment.sha.slice(0, 7)})`,
      ref: `deployment:${deployment.id}`,
    }))
}

export function compareOptions(viewing: Viewing, ctx: CompareContext): CompareOption[] {
  const [, ...earlier] = deployedOptions(ctx.deployments)
  const viewed = viewing.kind === 'draft' ? viewing.slug : null
  const drafts = ctx.drafts
    .filter(
      (draft) =>
        draft.slug !== viewed && !(draft.mine && (!ctx.onDraft || viewing.kind === 'mine')),
    )
    .map((draft) => ({
      key: `draft:${draft.slug}`,
      label: draft.mine ? 'Your draft' : `${draft.who}'s draft`,
      ref: draft.slug,
    }))
  const live: CompareOption[] =
    ctx.liveDeployed === false
      ? []
      : [
          {
            key: 'live',
            label: ctx.behind ? 'Live (changed since the draft started)' : 'Live',
            ref: 'live',
          },
        ]
  const main: CompareOption[] = ctx.mainAhead ? [{ key: 'main', label: 'Main', ref: 'main' }] : []
  if (viewing.kind === 'draft') return [DEFAULT_COMPARE, ...live, ...main, ...drafts, ...earlier]
  if (viewing.kind === 'main') return [...live, ...earlier, ...drafts]
  if (viewing.kind === 'mine' && ctx.onDraft)
    return [DEFAULT_COMPARE, ...live, ...main, ...drafts, ...earlier]
  if (earlier.length === 0)
    return [{ key: 'start', label: 'No earlier deployment', ref: '' }, ...main, ...drafts]
  return [...earlier, ...main, ...drafts]
}

export function resolveCompare(options: CompareOption[], key: string | null): CompareOption {
  return options.find((option) => option.key === key) ?? options[0] ?? DEFAULT_COMPARE
}
