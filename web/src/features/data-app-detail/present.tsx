import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  Timestamp,
  parseTimestamp,
  type PageHeaderFact,
  type PageHeaderStatus,
} from '../../patterns'
import { runStatus, sentenceWord, type StatusTone } from '../../patterns/statusWords'
import { NOT_PUBLISHED, appStatus as listStatus, isUnpublished } from '../artifacts-filters/appRows'
import { ownerOf } from '../data-apps-index/types'
import { HOSTED, HOSTING_LABEL, hostingWord, LINKED } from '../data-apps-index/state'
import type { DataAppDetail } from './types'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const VISIBILITY_LABEL: Record<DataAppDetail['visibility'], string> = {
  private: 'Private',
  shared: 'Specific groups',
  workspace: 'Everyone',
}

export function sharingReadout(app: DataAppDetail): string {
  return VISIBILITY_LABEL[app.visibility]
}

export function appState(
  app: Pick<DataAppDetail, 'state' | 'state_label'> & { state_detail?: string | null },
): {
  tone: StatusTone
  label: string
} {
  if (app.state === 'running') return { label: 'Running', tone: 'ready' }
  if (app.state === 'failed' || app.state === 'error') return { label: 'Failed', tone: 'failed' }
  if (app.state === 'stopped') return { label: 'Stopped', tone: 'stopped' }
  if (app.state === 'deploying' && app.state_detail === 'waking')
    return { label: 'Starting', tone: 'running' }
  if (app.state === 'deploying') return { label: 'Deploying', tone: 'running' }
  if (app.state === 'sleeping') return { label: 'Sleeping', tone: 'paused' }
  if (app.state === 'created') return { label: NOT_PUBLISHED, tone: 'draft' }
  return { label: sentenceWord(app.state_label || app.state), tone: 'draft' }
}

export function jobRunMark(status: string): { tone: StatusTone; label: string } {
  return runStatus(status === 'timed_out' || status === 'lost' ? 'failed' : status, null)
}

export function linkedBadge(app: Pick<DataAppDetail, 'kind'>): ReactNode {
  return app.kind === 'linked' ? (
    <Badge color="gray-inverse">{hostingWord(LINKED)}</Badge>
  ) : undefined
}

export function appStatus(app: DataAppDetail): PageHeaderStatus | undefined {
  const mark = listStatus(app)
  if (mark) return { label: mark.label, tone: mark.tone }
  if (isUnpublished(app)) return { label: NOT_PUBLISHED, tone: 'draft' }
  return undefined
}

export function appStatusLabel(app: DataAppDetail): string {
  const status = appStatus(app)
  if (status && 'label' in status) return status.label
  if (app.kind === 'linked') return hostingWord(LINKED)
  return !app.state || app.state === 'running' ? 'Ready' : appState(app).label
}

export function appFacts(app: DataAppDetail): PageHeaderFact[] {
  const owner = ownerOf(app)
  const facts: PageHeaderFact[] = [
    owner ? { label: 'Owner', value: owner } : { label: 'Source', value: 'Keboola' },
  ]
  facts.push({
    label: HOSTING_LABEL,
    value: hostingWord(app.kind === 'linked' ? LINKED : HOSTED),
  })
  if (app.data_package_ids.length > 0) {
    facts.push({
      label: 'Data packages',
      value: String(app.data_package_ids.length),
      hint: app.data_package_ids.join(', '),
    })
  }
  if (app.kind === 'hosted' && parseTimestamp(app.last_deploy_at)) {
    facts.push({
      label: 'Deployed',
      value: <Timestamp value={app.last_deploy_at} />,
    })
  }
  facts.push({
    label: 'URL',
    wide: true,
    value:
      app.reachable && !app.trashed_at ? (
        <AppLink href={app.url} title={app.url} external className={TEXT_LINK}>
          {app.url}
        </AppLink>
      ) : (
        <code title={app.url}>{app.url}</code>
      ),
  })
  return facts
}
