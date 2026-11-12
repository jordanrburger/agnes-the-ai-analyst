import { Badge } from '@keboola/design'
import { Link } from '@tanstack/react-router'
import type { Column } from '../../../patterns'
import type { WalletNotice } from '../api/notices'
import { explainNoticePrompt } from '../assist/askAgent'
import { AskAgentLink } from '../assist/AskAgentLink'
import { isWalletHref } from '../shell/network'
import { MUTED } from '../shell/StatusBadge'
import { utcText } from '../ui'
import { noticeKindText, RELATED_TEXT, SEVERITY_TEXT, WORKFLOW_TEXT } from './kinds'
import { MessageText } from './MessageText'
import { NoticeActions, NoticeStatus } from './NoticeWorkflow'

const SEVERITY_COLOR = {
  urgent: 'orange-inverse',
  warning: 'amber-inverse',
  info: 'gray-inverse',
} as const

function Related({ related }: { related: WalletNotice['related'] }) {
  if (!related) return <span className={MUTED}>None</span>
  const label = `${RELATED_TEXT[related.type] ?? 'Related record'} ${related.id}`
  return isWalletHref(related.href) ? <Link to={related.href}>{label}</Link> : <span>{label}</span>
}

export function noticeColumns(
  network?: string | null,
  canChat = false,
  canManage = false,
): Column<WalletNotice>[] {
  const columns: Column<WalletNotice>[] = [
    {
      id: 'severity',
      header: 'Severity',
      cell: (n) => (
        <Badge color={SEVERITY_COLOR[n.severity]}>{SEVERITY_TEXT[n.severity] ?? n.severity}</Badge>
      ),
    },
    {
      id: 'event',
      header: 'Event',
      cell: (n) => {
        const kind = noticeKindText(n.kind, n.title)
        return (
          <div className="tw:flex tw:flex-col tw:gap-1">
            <strong>{kind.label}</strong>
            <span className={MUTED}>{`Workflow: ${WORKFLOW_TEXT[n.workflow] ?? n.workflow}`}</span>
            <MessageText text={n.message} network={network} />
            <span className={MUTED}>{kind.description}</span>
            <details>
              <summary>Technical detail</summary>
              <dl className="tw:flex tw:flex-col tw:gap-1">
                <div>
                  <dt className={MUTED}>Kind</dt>
                  <dd>
                    <code>{n.kind}</code>
                  </dd>
                </div>
                {n.title !== kind.label && (
                  <div>
                    <dt className={MUTED}>Notice title</dt>
                    <dd>{n.title}</dd>
                  </div>
                )}
                <div>
                  <dt className={MUTED}>Notice ID</dt>
                  <dd>
                    <code>{n.id}</code>
                  </dd>
                </div>
                <div>
                  <dt className={MUTED}>Incident</dt>
                  <dd>
                    <code>{n.incident_key}</code>
                  </dd>
                </div>
              </dl>
            </details>
          </div>
        )
      },
    },
    { id: 'related', header: 'Related record', cell: (n) => <Related related={n.related} /> },
    {
      id: 'time',
      header: 'Time',
      cell: (n) => (
        <div className="tw:flex tw:flex-col">
          <span>{utcText(n.created_at)}</span>
          <span className={MUTED}>
            {n.delivered_at ? `Sent ${utcText(n.delivered_at)}` : 'Not sent yet'}
          </span>
        </div>
      ),
    },
    { id: 'status', header: 'Status', cell: (n) => <NoticeStatus notice={n} /> },
  ]
  if (canManage)
    columns.push({
      id: 'actions',
      header: 'Actions',
      cell: (n) => (n.workflow === 'activity' ? null : <NoticeActions notice={n} />),
    })
  if (!canChat) return columns
  return [
    ...columns,
    {
      id: 'assist',
      header: 'Ask an agent',
      cell: (n) => (
        <AskAgentLink
          prompt={explainNoticePrompt(n)}
          label="Explain this"
          canChat={canChat}
          size="small"
        />
      ),
    },
  ]
}
