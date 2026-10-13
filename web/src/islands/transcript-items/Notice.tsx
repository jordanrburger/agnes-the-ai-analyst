import { Alert, Button } from '@keboola/design'
import { NOTICE_ACTION, type NoticeDetail } from './events'

type Props = { notice: NoticeDetail; retired: boolean }

export function Notice({ notice, retired }: Props) {
  const act = () =>
    document.dispatchEvent(new CustomEvent(NOTICE_ACTION, { detail: { id: notice.id } }))
  return (
    <Alert
      variant={notice.tone === 'error' ? 'error' : notice.tone === 'info' ? 'info' : 'warning'}
      role="status"
      actions={
        notice.actionLabel && !retired ? (
          <Button variant="primary" size="small" onClick={act}>
            {notice.actionLabel}
          </Button>
        ) : undefined
      }
    >
      <span>{notice.text}</span>
      {notice.detail && (
        <details className="transcript-notice__details">
          <summary>Technical details</summary>
          <code>{notice.detail}</code>
        </details>
      )}
    </Alert>
  )
}
