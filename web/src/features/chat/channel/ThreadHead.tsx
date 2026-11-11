import { Button, TextInput } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../../patterns'

export const ThreadHead = ({
  title,
  closed,
  archived,
  busy,
  fixed = false,
  onRename,
  onSetClosed,
}: {
  title: string
  closed: boolean
  archived: boolean
  busy: boolean
  fixed?: boolean
  onRename: (title: string) => Promise<boolean>
  onSetClosed: (closed: boolean) => Promise<boolean>
}) => {
  const [renaming, setRenaming] = useState(false)
  const [draft, setDraft] = useState(title)
  const [confirming, setConfirming] = useState(false)
  const save = async () => {
    const value = draft.trim()
    if (!value) return
    if (await onRename(value)) setRenaming(false)
  }
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
      <h3 className="tw:m-0 tw:min-w-0 tw:truncate tw:text-base tw:font-semibold" title={title}>
        {title}
      </h3>
      {renaming && (
        <form
          className="tw:flex tw:items-center tw:gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            void save()
          }}
        >
          <TextInput
            aria-label="Team topic title"
            maxLength={120}
            autoComplete="off"
            autoFocus
            value={draft}
            onValueChange={setDraft}
          />
          <Button
            type="submit"
            variant="primary"
            size="small"
            disabled={busy}
            disabledReason={draft.trim() ? undefined : 'Enter a title.'}
          >
            Save
          </Button>
          <Button type="button" variant="invisible" size="small" onClick={() => setRenaming(false)}>
            Cancel
          </Button>
        </form>
      )}
      {!fixed && (
        <div className="tw:flex tw:items-center tw:gap-2">
          {!renaming && (
            <Button
              variant="invisible"
              size="small"
              disabledReason={archived ? 'This topic is archived.' : undefined}
              onClick={() => {
                setDraft(title)
                setRenaming(true)
              }}
            >
              Rename
            </Button>
          )}
          <Button
            variant="secondary"
            size="small"
            disabled={busy}
            disabledReason={archived ? 'This topic is archived.' : undefined}
            onClick={() => (closed ? void onSetClosed(false) : setConfirming(true))}
          >
            {closed ? 'Reopen' : 'Mark done'}
          </Button>
        </div>
      )}
      <ConfirmAction
        open={confirming}
        title="Mark this team topic done?"
        body="It is marked done for everyone in the channel. Anyone can reopen it later."
        confirmLabel="Mark done"
        tone="primary"
        busy={busy}
        onCancel={() => setConfirming(false)}
        onConfirm={() => {
          void onSetClosed(true).then((ok) => {
            if (ok) setConfirming(false)
          })
        }}
      />
    </div>
  )
}
