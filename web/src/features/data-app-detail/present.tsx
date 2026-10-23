import { Badge, Link } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  Timestamp,
  parseTimestamp,
  type PageHeaderFact,
  type PageHeaderStatus,
} from '../../patterns'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import type { DataAppDetail } from './types'

const VISIBILITY_LABEL: Record<DataAppDetail['visibility'], string> = {
  private: 'Private',
  shared: 'Specific groups',
  workspace: 'Everyone',
}

export function sharingReadout(app: DataAppDetail): string {
  return VISIBILITY_LABEL[app.visibility]
}

export function appState(app: Pick<DataAppDetail, 'state' | 'state_label'>): {
  tone: StatusTone
  label: string
} {
  if (app.state === 'running') return { label: 'Running', tone: 'ready' }
  if (app.state === 'failed' || app.state === 'error') return { label: 'Failed', tone: 'failed' }
  if (app.state === 'stopped') return { label: 'Stopped', tone: 'stopped' }
  if (app.state === 'deploying') return { label: 'Deploying', tone: 'running' }
  if (app.state === 'sleeping') return { label: 'Sleeping', tone: 'paused' }
  return { label: sentenceWord(app.state_label || app.state), tone: 'draft' }
}

export function linkedBadge(app: Pick<DataAppDetail, 'kind'>): ReactNode {
  return app.kind === 'linked' ? <Badge color="gray-inverse">Linked</Badge> : undefined
}

export function appStatus(app: DataAppDetail): PageHeaderStatus | undefined {
  if (app.kind === 'linked') return undefined
  if (app.state === 'failed' || app.state === 'error') return { label: 'Failed', tone: 'failed' }
  if (app.state === 'stopped') return { label: 'Stopped', tone: 'stopped' }
  if (app.state === 'deploying') return { label: 'Publishing', tone: 'running' }
  if (app.state === 'created') return { label: 'Not published yet', tone: 'draft' }
  return undefined
}

export function appStatusLabel(app: DataAppDetail): string {
  const status = appStatus(app)
  if (status && 'label' in status) return status.label
  if (app.kind === 'linked') return 'Linked'
  return !app.state || app.state === 'running' ? 'Ready' : appState(app).label
}

export function appFacts(app: DataAppDetail): PageHeaderFact[] {
  const facts: PageHeaderFact[] = [
    {
      label: app.kind === 'linked' ? 'Source' : 'Owner',
      value: app.kind === 'linked' ? 'Keboola' : app.owner_email,
    },
  ]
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
    value: app.reachable ? (
      <Link href={app.url} title={app.url}>
        {app.url} ↗
      </Link>
    ) : (
      <code title={app.url}>{app.url}</code>
    ),
  })
  return facts
}
