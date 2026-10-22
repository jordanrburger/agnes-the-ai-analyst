import { Link } from '@keboola/design'
import {
  Timestamp,
  parseTimestamp,
  type PageHeaderFact,
  type PageHeaderStatus,
} from '../../patterns'
import { NOT_PUBLISHED, appStatus as listStatus, isUnpublished } from '../artifacts-filters/appRows'
import type { DataAppDetail } from './types'

const VISIBILITY_LABEL: Record<DataAppDetail['visibility'], string> = {
  private: 'Private',
  shared: 'Specific groups',
  workspace: 'Everyone',
}

export function sharingReadout(app: DataAppDetail): string {
  return VISIBILITY_LABEL[app.visibility]
}

export function appStatus(app: DataAppDetail): PageHeaderStatus {
  if (app.kind === 'linked') return { label: 'Linked' }
  if (app.state === 'running') return { label: 'Running', color: 'green-inverse' }
  if (app.state === 'failed') return { label: 'Failed', color: 'red' }
  if (app.state === 'stopped') return { label: 'Stopped' }
  return { label: app.state_label || app.state }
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
