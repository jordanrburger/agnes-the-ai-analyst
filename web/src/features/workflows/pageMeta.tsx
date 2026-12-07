import { Fragment, type ReactNode } from 'react'
import { AppLink, formatTimestamp } from '../../patterns'
import { workflowPage } from './paths'
import { personLabel, triggerText, type WorkflowState } from './present'
import type { Definition, NextSchedule, Viewer, WorkflowShow } from './types'
import { currentBrand } from '../../brand'

interface MetaPart {
  id: string
  node: ReactNode
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

export function plainText(markdown: string): string {
  return markdown
    .replace(/```/g, ' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/<[^>]*>/g, '')
    .replace(/^\s{0,3}(?:#{1,6}|>|[-*+]|\d+[.)])\s+/gm, '')
    .replace(/(\*\*|__|\*|`|~~)/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

const SUBTITLE_MAX = 140

export function subtitleOf(
  definition: Definition | null | undefined,
  title: string,
): { line: string; full: string } {
  const description = text(definition?.description)
  const first = description.split(/\n\s*\n/)[0] ?? ''
  const full = plainText(first) || text(definition?.goal)
  if (full.toLowerCase() === title.trim().toLowerCase()) return { line: '', full: '' }
  const line = full.length > SUBTITLE_MAX ? `${full.slice(0, SUBTITLE_MAX).trimEnd()}…` : full
  return { line, full }
}

export function metaParts({
  show,
  viewer,
  state,
  schedule,
}: {
  show: WorkflowShow
  viewer: Viewer
  state: WorkflowState
  schedule: NextSchedule | null | undefined
}): MetaPart[] {
  const parts: MetaPart[] = []
  if (show.instance) parts.push({ id: 'owner', node: `runs as ${currentBrand().full}` })
  else if (show.owner_user_id && show.owner_user_id !== viewer.id)
    parts.push({
      id: 'owner',
      node: `owned by ${personLabel(show.owner_name, show.owner_email, show.owner_user_id, viewer)}`,
    })
  const definition = show.version?.definition as Definition | null | undefined
  if (definition) {
    const next =
      schedule?.status === 'scheduled' && schedule.next_at
        ? `, next ${formatTimestamp(schedule.next_at)}`
        : ''
    const starts = triggerText(definition)
    parts.push({ id: 'starts', node: `${starts.charAt(0).toLowerCase()}${starts.slice(1)}${next}` })
  }
  const latest = show.versions[0]?.version_number ?? null
  const active = show.active_version ?? null
  if (latest !== null && (active === null ? state.kind !== 'draft' : latest > active))
    parts.push({ id: 'version', node: `Version ${latest} is saved, not active` })
  if (
    !show.instance &&
    show.owner_user_id &&
    show.owner_user_id !== viewer.id &&
    latest !== null &&
    active === null &&
    state.kind === 'draft'
  )
    parts.push({
      id: 'activate',
      node: `Only ${personLabel(show.owner_name, show.owner_email, show.owner_user_id, viewer)} can activate it`,
    })
  const grant = show.job_grant
  if (show.instance && grant)
    parts.push({
      id: 'grant',
      node: (
        <AppLink
          className="fact-line__fact"
          href={`${workflowPage(show.artifact_id, true)}?tab=settings#workflow-job-grant`}
        >
          {`runs ${grant.job_name} of ${grant.app_name ?? grant.app_slug}`}
        </AppLink>
      ),
    })
  return parts
}

export function MetaLine({ parts }: { parts: MetaPart[] }) {
  const sentences = [
    parts.filter((part) => part.id !== 'version' && part.id !== 'activate'),
    parts.filter((part) => part.id === 'version'),
    parts.filter((part) => part.id === 'activate'),
  ].filter((group) => group.length > 0)
  return (
    <>
      {sentences.map((group, at) => (
        <Fragment key={group[0]?.id}>
          {at > 0 ? ' ' : ''}
          {group.map((part, index) => (
            <Fragment key={part.id}>
              {index === 0 ? '' : index === group.length - 1 ? ' and ' : ', '}
              {index === 0 && typeof part.node === 'string'
                ? part.node.charAt(0).toUpperCase() + part.node.slice(1)
                : part.node}
            </Fragment>
          ))}
          .
        </Fragment>
      ))}
    </>
  )
}
