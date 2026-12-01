import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect, useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { placeErrors } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import { DialogShell } from '../../patterns/DialogShell'
import { brainScoreKeys } from './api'

export function NewSetDialog({
  api,
  open,
  onClose,
}: {
  api: ApiClient
  open: boolean
  onClose: () => void
}) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const nameId = useId()
  const [title, setTitle] = useState('')
  useEffect(() => {
    if (open) setTitle('')
  }, [open])
  const create = useMutation({
    mutationFn: () =>
      unwrap(api.POST('/api/admin/brain-score/sets', { body: { title: title.trim() } })),
    meta: { success: 'Set created.', errorShownInline: true },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: ['brain-score', 'sets'] })
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.summary })
      onClose()
      void router.navigate({ href: `/knowledge/score/${created.id}` })
    },
  })
  const server = placeErrors(create.error, { title: [] })
  const close = () => {
    create.reset()
    onClose()
  }
  return (
    <DialogShell
      open={open}
      title="New set"
      initialFocusId={nameId}
      error={server.rest}
      onDismiss={close}
      dirty={title !== ''}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={create.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={create.isPending}
            disabledReason={title.trim() ? undefined : 'Enter a name first.'}
            onClick={() => create.mutate()}
          >
            {create.isPending ? 'Creating…' : 'Create'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('title') ? 'error' : 'default'}>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput
          id={nameId}
          value={title}
          maxLength={200}
          onValueChange={setTitle}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && title.trim() && !create.isPending) create.mutate()
          }}
        />
        {server.at('title') && <FormGroup.Error role="alert">{server.at('title')}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}
