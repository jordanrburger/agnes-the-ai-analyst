import { Button, Checkbox, FormGroup, Label, PasswordInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { syncScheduleFacts } from './format'
import type { Marketplace, UpdateMarketplaceRequest } from './types'

export interface EditSheetProps {
  marketplace: Marketplace
  submitting: boolean
  onSubmit: (payload: UpdateMarketplaceRequest) => void
  onValidationError: (message: string) => void
}

export function EditSheetBody({
  marketplace,
  submitting,
  onSubmit,
  onValidationError,
}: EditSheetProps) {
  const [name, setName] = useState(marketplace.name || '')
  const [url, setUrl] = useState(marketplace.url || '')
  const [branch, setBranch] = useState(marketplace.branch || '')
  const [ref, setRef] = useState(marketplace.ref || '')
  const [description, setDescription] = useState(marketplace.description || '')
  const [curatorName, setCuratorName] = useState(marketplace.curator_name || '')
  const [curatorEmail, setCuratorEmail] = useState(marketplace.curator_email || '')
  const [token, setToken] = useState('')
  const [clearToken, setClearToken] = useState(false)

  useEffect(() => {
    setName(marketplace.name || '')
    setUrl(marketplace.url || '')
    setBranch(marketplace.branch || '')
    setRef(marketplace.ref || '')
    setDescription(marketplace.description || '')
    setCuratorName(marketplace.curator_name || '')
    setCuratorEmail(marketplace.curator_email || '')
    setToken('')
    setClearToken(false)
  }, [marketplace])

  const facts = syncScheduleFacts(marketplace)

  const handleSubmit = () => {
    const trimmedName = name.trim()
    const trimmedUrl = url.trim()
    const trimmedCuratorName = curatorName.trim()
    const trimmedCuratorEmail = curatorEmail.trim()
    if (!trimmedName || !trimmedUrl) {
      onValidationError('Name and URL cannot be empty')
      return
    }
    if (branch.trim() && ref.trim()) {
      onValidationError('Branch and ref are mutually exclusive — set only one')
      return
    }
    if (!trimmedCuratorName || !trimmedCuratorEmail) {
      onValidationError('Curator full name and email are required')
      return
    }
    const payload: UpdateMarketplaceRequest = {
      name: trimmedName,
      url: trimmedUrl,
      branch: branch.trim(),
      ref: ref.trim(),
      description,
      curator_name: trimmedCuratorName,
      curator_email: trimmedCuratorEmail,
    }
    if (clearToken) {
      payload.token = ''
    } else if (token) {
      payload.token = token
    }
    onSubmit(payload)
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <FormGroup>
        <Label htmlFor="edit-name">Display name</Label>
        <FormGroup.TextInput
          id="edit-name"
          autoComplete="off"
          value={name}
          onValueChange={setName}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-url">Git URL (https://)</Label>
        <FormGroup.TextInput id="edit-url" autoComplete="off" value={url} onValueChange={setUrl} />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-branch">Branch</Label>
        <FormGroup.TextInput
          id="edit-branch"
          placeholder="leave empty for remote HEAD"
          autoComplete="off"
          value={branch}
          onValueChange={setBranch}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-ref">Pin to tag or commit SHA</Label>
        <FormGroup.TextInput
          id="edit-ref"
          placeholder="e.g. v1.2.3 or a 40-char commit SHA"
          autoComplete="off"
          value={ref}
          onValueChange={setRef}
        />
        <FormGroup.Help>Mutually exclusive with Branch.</FormGroup.Help>
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-description">Description</Label>
        <FormGroup.Textarea
          id="edit-description"
          autoComplete="off"
          value={description}
          onValueChange={setDescription}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-curator-name">
          Curator full name <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="edit-curator-name"
          autoComplete="off"
          value={curatorName}
          onValueChange={setCuratorName}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-curator-email">
          Curator email <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="edit-curator-email"
          type="email"
          autoComplete="off"
          value={curatorEmail}
          onValueChange={setCuratorEmail}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="edit-token">Access token (leave empty to keep current)</Label>
        <PasswordInput
          id="edit-token"
          autoComplete="off"
          allowPasswordToggle
          disabled={clearToken}
          value={token}
          onValueChange={setToken}
        />
      </FormGroup>

      <Checkbox
        id="edit-clear-token"
        checked={clearToken}
        onCheckedChange={(checked) => {
          setClearToken(checked === true)
          if (checked) setToken('')
        }}
        description="Clear the stored token (this marketplace becomes public / unauthenticated)"
      />

      <FormGroup>
        <Label htmlFor="edit-sync-schedule">Sync schedule</Label>
        <FormGroup.TextInput
          id="edit-sync-schedule"
          disabled
          value={facts.cadence}
          onValueChange={() => {}}
        />
        <FormGroup.Help>
          {facts.syncable
            ? `Next run ${facts.next}. ${facts.status} Instance-wide — not editable per marketplace yet.`
            : 'Bundled content ships with Agnes and is re-seeded on boot; there is no git remote to pull from, so nothing is scheduled.'}
        </FormGroup.Help>
      </FormGroup>

      <Button
        type="button"
        variant="primary"
        className="tw:self-start"
        disabled={submitting}
        onClick={handleSubmit}
      >
        {submitting ? 'Saving…' : 'Save changes'}
      </Button>
    </div>
  )
}
