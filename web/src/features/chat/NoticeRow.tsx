import { Button, ChatNotice } from '@keboola/design'
import { ChatInlineNotice } from '../../patterns'
import type { ChatNotice as Notice } from './model'

export const STOPPED_NOTICE_PREFIX = 'stopped-'

export const STOPPED_TEXT = 'This answer was stopped.'

export const isStoppedNotice = (notice: Notice) =>
  notice.id.startsWith(STOPPED_NOTICE_PREFIX) || notice.text === STOPPED_TEXT

export interface PluginCheckActions {
  continueWithoutPlugins: (notice: Notice) => void
  retry: (notice: Notice) => void
}

export const NoticeRow = ({
  notice,
  onContinue,
  onRetry,
  pluginCheck = null,
  onSetupEngine = null,
  inline = false,
}: {
  notice: Notice
  onContinue: (() => void) | null
  onRetry: (() => void) | null
  pluginCheck?: PluginCheckActions | null
  onSetupEngine?: (() => void) | null
  inline?: boolean
}) => {
  if (notice.pluginsCheck && pluginCheck) {
    const retry = { label: 'Retry', onClick: () => pluginCheck.retry(notice) }
    return notice.pluginsCheck.withoutPlugins ? (
      <ChatInlineNotice
        tone={notice.tone}
        details={notice.details}
        action={{
          label: 'Continue without plugins',
          onClick: () => pluginCheck.continueWithoutPlugins(notice),
        }}
        secondaryAction={retry}
      >
        {notice.text}
      </ChatInlineNotice>
    ) : (
      <ChatInlineNotice tone={notice.tone} details={notice.details} action={retry}>
        {notice.text}
      </ChatInlineNotice>
    )
  }
  if (inline && isStoppedNotice(notice))
    return (
      <ChatInlineNotice
        tone="stopped"
        action={onRetry ? { label: 'Ask again', onClick: onRetry } : undefined}
      >
        Stopped
      </ChatInlineNotice>
    )
  const action = notice.action
    ? { label: notice.action.label, run: notice.action.run }
    : notice.cause === 'engine'
      ? onSetupEngine
        ? { label: 'Set up chat', run: onSetupEngine }
        : null
      : notice.resumable && onContinue
        ? { label: 'Continue', run: onContinue }
        : (notice.retry || notice.reask) && onRetry
          ? { label: notice.resendId ? 'Send again' : 'Ask again', run: onRetry }
          : null
  if (inline)
    return (
      <ChatInlineNotice
        tone={notice.tone}
        details={notice.details}
        action={action ? { label: action.label, onClick: action.run } : undefined}
      >
        {notice.text}
      </ChatInlineNotice>
    )
  return (
    <ChatNotice
      tone={notice.tone}
      details={notice.details}
      action={
        action ? (
          <Button variant="secondary" size="small" onClick={action.run}>
            {action.label}
          </Button>
        ) : undefined
      }
    >
      {notice.text}
    </ChatNotice>
  )
}
