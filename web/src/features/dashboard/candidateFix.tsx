import { Button } from '@keboola/design'
import { RotateCw, Sparkles } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { AppLink } from '../../patterns'
import type { TileCandidate, homeDashboardApi } from './api'
import { fixPrompt, type FailureFix } from './tileView'

type Client = ReturnType<typeof homeDashboardApi>

export interface CandidateFailure {
  fix: FailureFix
  detail?: string
  connection?: string
}

export type FixTarget = Pick<TileCandidate, 'artifact_id' | 'query_name' | 'artifact_title'>

const CREDENTIAL_FIXES: ReadonlySet<FailureFix> = new Set(['connect', 'data_account'])

export const credentialFailure = (failure: CandidateFailure | undefined) =>
  failure && CREDENTIAL_FIXES.has(failure.fix) ? failure : undefined

export interface CandidateFix {
  action?: ReactNode
  hint?: string
  technical?: string
}

const whoFixes = (ownerName: string | null) =>
  ownerName ? `${ownerName}, its owner, can fix it.` : 'Its owner can fix it.'

const whoConnects = (ownerName: string | null) =>
  ownerName
    ? `${ownerName}, its owner, can connect that account or pick another one.`
    : 'Its owner can connect that account or pick another one.'

const connectionsHref = (connection?: string) =>
  connection
    ? `/settings/connections?tool=${encodeURIComponent(`credential:${connection}`)}`
    : '/settings/connections'

const artifactHref = (artifactId: string, section = '') =>
  `/artifacts/${encodeURIComponent(artifactId)}${section}`

export function useCandidateFix({
  client,
  candidate,
  failure,
  brand,
  retrying,
  onRetry,
  onFix,
}: {
  client: Client
  candidate: FixTarget
  failure: CandidateFailure | undefined
  brand: string
  retrying: boolean
  onRetry: () => void
  onFix?: (prompt: string) => void
}): CandidateFix {
  const access = useQuery({
    queryKey: ['home-dashboard', 'artifact-access', candidate.artifact_id],
    queryFn: () => client.artifactAccess(candidate.artifact_id),
    enabled: failure?.fix === 'fix_query' || failure?.fix === 'data_account',
    staleTime: 5 * 60_000,
    retry: false,
  })
  if (!failure) return {}
  const technical = failure.detail
  const open = (
    <AppLink href={artifactHref(candidate.artifact_id)} className="landing-card__link">
      Open artifact
    </AppLink>
  )
  if (failure.fix === 'retry')
    return {
      technical,
      action: (
        <Button variant="secondary" size="small" disabled={retrying} onClick={onRetry}>
          <RotateCw size={14} aria-hidden />
          Try again
        </Button>
      ),
    }
  if (failure.fix === 'open') return { technical, action: open }
  if (failure.fix === 'none') return { technical }
  if (failure.fix === 'connect')
    return {
      technical,
      action: (
        <AppLink href={connectionsHref(failure.connection)} className="landing-card__link">
          Connect your account
        </AppLink>
      ),
    }
  if (!access.data) return { technical, action: open }
  if (failure.fix === 'data_account')
    return access.data.canEdit
      ? {
          technical,
          action: (
            <AppLink
              href={artifactHref(candidate.artifact_id, '#pd-data')}
              className="landing-card__link"
            >
              Change its technical account
            </AppLink>
          ),
        }
      : { technical, action: open, hint: whoConnects(access.data.ownerName) }
  if (!access.data.canEdit)
    return { technical, action: open, hint: whoFixes(access.data.ownerName) }
  const prompt = fixPrompt({
    query: candidate.query_name,
    title: candidate.artifact_title ?? 'Artifact',
    error: failure.detail,
  })
  return {
    technical,
    action: (
      <>
        {onFix && (
          <Button variant="secondary" size="small" onClick={() => onFix(prompt)}>
            <Sparkles size={14} aria-hidden />
            Fix with {brand}
          </Button>
        )}
        {open}
      </>
    ),
  }
}
