import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { ChannelFields } from '../artifacts-filters/ChannelFields'
import { useChannelDraft, type ChannelDraftOptions } from '../artifacts-filters/useChannelDraft'
import type { WatchChannel } from '../artifacts-filters/watchChannelApi'
import type { ArtifactWatchesApi, ChannelPatch } from './api'
import { LineText, SEND_TEST, useChannelTest } from './useChannelTest'

export type ChannelEditOptions = Omit<ChannelDraftOptions, 'editing'>

export interface EditChannelDialogProps {
  api: ArtifactWatchesApi
  channel: WatchChannel
  options: ChannelEditOptions
  onClose: () => void
  onSaved: () => void
}

export function EditChannelDialog({
  api,
  channel,
  options,
  onClose,
  onSaved,
}: EditChannelDialogProps) {
  const draft = useChannelDraft({ ...options, editing: channel })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [moved, setMoved] = useState(false)
  const [paused, setPaused] = useState(channel.active === false)
  const test = useChannelTest(api, channel.id)

  const save = async () => {
    setError(null)
    let patch: ChannelPatch
    try {
      patch = draft.changes()
    } catch (e) {
      setError(humanError(e))
      return
    }
    if (!Object.keys(patch).length) {
      onClose()
      return
    }
    setBusy(true)
    try {
      await api.updateChannel(channel.id, patch)
      onSaved()
      if (patch.url) setMoved(true)
      else {
        toast.success('Channel saved')
        onClose()
      }
    } catch (e) {
      setError(humanError(e))
    } finally {
      setBusy(false)
    }
  }

  const resume = async () => {
    setBusy(true)
    try {
      await api.updateChannel(channel.id, { active: true })
      setPaused(false)
      toast.success('Channel resumed')
      onSaved()
    } catch (e) {
      setError(humanError(e))
    } finally {
      setBusy(false)
    }
  }

  if (moved)
    return (
      <DialogShell
        open
        title="Channel saved"
        error={error ?? undefined}
        body={
          paused
            ? 'Every artifact that uses this channel now goes to the new URL, but the channel is paused: nothing is sent until you resume it.'
            : 'Every artifact that uses this channel now goes to the new URL. Send a test to check that it arrives.'
        }
        onDismiss={onClose}
        actions={
          <>
            <Button variant="invisible" onClick={onClose}>
              Done
            </Button>
            {paused && (
              <Button variant="secondary" onClick={() => void resume()} disabled={busy}>
                Resume
              </Button>
            )}
            <Button onClick={() => void test.sendTest()} disabled={test.testing}>
              {test.testing ? 'Sending…' : SEND_TEST}
            </Button>
          </>
        }
      >
        {test.result && (
          <span role="status" className="tw:text-sm">
            <LineText line={test.result} />
          </span>
        )}
      </DialogShell>
    )

  return (
    <DialogShell
      open
      title={`Edit ${channel.name ?? 'channel'}`}
      body="Every artifact that uses this channel follows the change. What you follow through it and its signing secret stay."
      error={error ?? undefined}
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => void save()} disabled={busy}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <ChannelFields draft={draft} />
    </DialogShell>
  )
}
