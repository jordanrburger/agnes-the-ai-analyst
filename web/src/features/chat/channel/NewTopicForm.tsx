import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Button, TextInput } from '@keboola/design'
import { useState } from 'react'
import { Note } from '../../../patterns'
import { channelKeys, type ChannelViewClient } from './channelApi'
import { START_TOPIC_FAILED, failureText, lockCodeOf } from './channelCopy'

export const NewTopicForm = ({
  client,
  channelId,
  onCreated,
}: {
  client: ChannelViewClient
  channelId: string
  onCreated: (threadId: string) => void
}) => {
  const queryClient = useQueryClient()
  const [title, setTitle] = useState('')
  const [error, setError] = useState<string | null>(null)
  const create = useMutation({
    mutationFn: (value: string) => client.createThread(channelId, value),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const submit = async () => {
    const value = title.trim()
    if (!value) return
    setError(null)
    try {
      const thread = await create.mutateAsync(value)
      setTitle('')
      await queryClient.invalidateQueries({ queryKey: channelKeys.threadsOf(channelId) })
      onCreated(thread.id)
    } catch (failure) {
      if (lockCodeOf(failure)) {
        void queryClient.invalidateQueries({ queryKey: channelKeys.channel(channelId) })
        return
      }
      setError(failureText(failure, START_TOPIC_FAILED))
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <form
        className="tw:flex tw:items-center tw:gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <TextInput
          aria-label="New team topic title"
          placeholder="New team topic"
          maxLength={120}
          autoComplete="off"
          value={title}
          onValueChange={setTitle}
        />
        <Button
          type="submit"
          variant="secondary"
          size="small"
          disabled={create.isPending}
          disabledReason={title.trim() ? undefined : 'Enter a topic title.'}
        >
          Start
        </Button>
      </form>
      {error && <Note tone="danger">{error}</Note>}
    </div>
  )
}
