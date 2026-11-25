import { Button, FormGroup, Label, PasswordInput } from '@keboola/design'
import { useState } from 'react'
import { SidePanel } from '../../patterns'
import type { SemanticSource } from './types'

export interface SourceTokenPanelProps {
  source: SemanticSource | null
  busy: boolean
  saving: boolean
  onClose: () => void
  onSave: (token: string) => void
  onRemove: () => void
}

export function SourceTokenPanel({
  source,
  busy,
  saving,
  onClose,
  onSave,
  onRemove,
}: SourceTokenPanelProps) {
  const [token, setToken] = useState('')
  const [shownFor, setShownFor] = useState<string | null>(source?.id ?? null)
  if ((source?.id ?? null) !== shownFor) {
    setShownFor(source?.id ?? null)
    setToken('')
  }
  const stored = source?.secret_stored === true

  return (
    <SidePanel
      open={source !== null}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
      title={stored ? 'Replace access token' : 'Set access token'}
      subtitle={source ? (source.name || source.id) + ' · git repository' : undefined}
      footer={
        <>
          {stored && (
            <Button type="button" variant="danger" onClick={onRemove} disabled={busy}>
              Remove token
            </Button>
          )}
          <Button type="button" variant="invisible" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            onClick={() => onSave(token.trim())}
            disabled={busy || !token.trim()}
            disabledReason={busy || token.trim() ? undefined : 'Paste the token first.'}
          >
            {saving ? 'Saving…' : 'Save token'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="source-token">Access token</Label>
        <PasswordInput
          id="source-token"
          autoComplete="new-password"
          value={token}
          disabled={busy}
          placeholder={stored ? 'Paste a new token to replace the stored one' : 'Paste the token'}
          onValueChange={setToken}
        />
        <FormGroup.Help>
          {stored
            ? 'A token is stored for this source. It is never shown again.'
            : 'No token is stored for this source.'}{' '}
          It is encrypted and used for this source&apos;s clone ahead of any environment variable.
          Changing the repository host removes it.
        </FormGroup.Help>
      </FormGroup>
    </SidePanel>
  )
}
