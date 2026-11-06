import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi } from './api'
import { humanError } from '../../api/errorMessages'

export function TransferSection({
  client,
  artifactId,
}: {
  client: ArtifactDetailApi
  artifactId: string
}) {
  const id = useId()
  const queryClient = useQueryClient()
  const [owner, setOwner] = useState('')
  const [confirming, setConfirming] = useState(false)
  const transfer = useMutation({
    mutationFn: () => client.transferOwnership(artifactId, owner.trim()),
    onSuccess: () => {
      toast.success('Ownership transferred')
      setConfirming(false)
      setOwner('')
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
    },
  })
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        The new owner gets full control; you keep your current level.
      </p>
      <FormGroup>
        <Label htmlFor={id}>New owner user ID</Label>
        <TextInput id={id} value={owner} placeholder="usr_…" onValueChange={setOwner} />
      </FormGroup>
      <div>
        <Button
          variant="danger"
          onClick={() =>
            owner.trim() ? setConfirming(true) : toast("Enter the new owner's user ID", 'warning')
          }
        >
          Transfer
        </Button>
      </div>
      <ConfirmAction
        open={confirming}
        title="Transfer ownership?"
        body={`The artifact moves to ${owner.trim()}.`}
        confirmLabel="Transfer"
        tone="danger"
        busy={transfer.isPending}
        error={transfer.error ? humanError(transfer.error) : undefined}
        onCancel={() => setConfirming(false)}
        onConfirm={() => transfer.mutate()}
      />
    </div>
  )
}
