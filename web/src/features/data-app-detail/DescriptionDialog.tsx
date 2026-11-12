import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { humanError } from '../../api/errorMessages'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { DialogShell } from '../../patterns/DialogShell'
import { InfoTip } from '../../patterns/IconButton'
import { toast } from '../../patterns/toast'
import { dataAppDetailApi } from './api'
import { DETAIL_QUERY_KEY } from './keys'
import type { DataAppDetail } from './types'

const MAX_LENGTH = 500

export function DescriptionDialog({
  api,
  app,
  open,
  onClose,
}: {
  api: ApiClient
  app: DataAppDetail
  open: boolean
  onClose: () => void
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const current = app.description_override ?? app.description ?? ''
  const [text, setText] = useState(current)

  useEffect(() => {
    if (open) setText(current)
  }, [open, current])

  const save = useMutation({
    mutationFn: () =>
      client.patch(app.slug, { description: text.trim(), confirm_broad_share: false }),
    onSuccess: () => {
      toast('Description saved', 'success')
      onClose()
      return queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
    },
    meta: { errorShownInline: true },
  })

  return (
    <DialogShell
      open={open}
      title="Edit description"
      body="A short summary of what the app is for. People and agents search it to find the app. You can format it with Markdown."
      initialFocusId="app-description-text"
      error={save.isError ? humanError(save.error) : undefined}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={save.isPending || text.trim() === current.trim() ? 'secondary' : 'primary'}
            disabled={save.isPending}
            disabledReason={text.trim() === current.trim() ? 'Nothing to save yet.' : undefined}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Label htmlFor="app-description-text">Description (Markdown)</Label>
          <InfoTip label="How Markdown works here">
            Write plain text or Markdown: **bold**, *italic*, [a link](https://example.com), and
            lists with - . Headings show as bold text, images are not shown, and the app list shows
            the text without formatting.
          </InfoTip>
        </div>
        <Textarea
          id="app-description-text"
          value={text}
          onValueChange={setText}
          maxLength={MAX_LENGTH}
          disabled={save.isPending}
        />
      </FormGroup>
    </DialogShell>
  )
}
