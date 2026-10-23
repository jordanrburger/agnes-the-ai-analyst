import '../../patterns/patterns.css'
import { Note } from '../../patterns/Note'
import { NOTICE_ACTION, type NoticeDetail } from './events'

type Props = { notice: NoticeDetail; retired: boolean }

const TONE = { error: 'neutral', warn: 'warn', info: 'neutral' } as const
const ICON = { error: 'danger', warn: 'warn', info: 'neutral' } as const

export function Notice({ notice, retired }: Props) {
  const act = () =>
    document.dispatchEvent(new CustomEvent(NOTICE_ACTION, { detail: { id: notice.id } }))
  return (
    <div role="status" className="transcript-notice">
      <Note
        tone={TONE[notice.tone]}
        icon={ICON[notice.tone]}
        details={notice.detail ? { summary: 'Technical details', body: notice.detail } : undefined}
        actions={
          notice.actionLabel && !retired ? [{ label: notice.actionLabel, onClick: act }] : undefined
        }
      >
        {notice.text}
      </Note>
    </div>
  )
}
