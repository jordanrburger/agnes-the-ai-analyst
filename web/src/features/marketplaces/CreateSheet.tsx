import { Button, FormGroup, Label, PasswordInput } from '@keboola/design'
import { useState } from 'react'
import type { CreateMarketplaceRequest } from './types'

export interface CreateSheetProps {
  submitting: boolean
  onSubmit: (payload: CreateMarketplaceRequest) => void
  onValidationError: (message: string) => void
}

function deriveSlug(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
}

export function CreateSheetBody({ submitting, onSubmit, onValidationError }: CreateSheetProps) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugTouched, setSlugTouched] = useState(false)
  const [url, setUrl] = useState('')
  const [branch, setBranch] = useState('')
  const [ref, setRef] = useState('')
  const [description, setDescription] = useState('')
  const [curatorName, setCuratorName] = useState('')
  const [curatorEmail, setCuratorEmail] = useState('')
  const [token, setToken] = useState('')

  const handleSlugFocus = () => {
    if (slugTouched || slug) return
    setSlugTouched(true)
    setSlug(deriveSlug(name))
  }

  const handleSubmit = () => {
    const trimmedName = name.trim()
    const trimmedSlug = slug.trim().toLowerCase()
    const trimmedUrl = url.trim()
    const trimmedCuratorName = curatorName.trim()
    const trimmedCuratorEmail = curatorEmail.trim()
    if (!trimmedName || !trimmedSlug || !trimmedUrl) {
      onValidationError('Name, slug, and URL are required')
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
    onSubmit({
      name: trimmedName,
      slug: trimmedSlug,
      url: trimmedUrl,
      branch: branch.trim() || null,
      ref: ref.trim() || null,
      description: description.trim() || null,
      curator_name: trimmedCuratorName,
      curator_email: trimmedCuratorEmail,
      token: token || null,
    })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p>
        Register a git repository. It will be cloned into{' '}
        <code>$DATA_DIR/marketplaces/&lt;slug&gt;/</code> and fast-forwarded every night at 03:00
        UTC.
      </p>

      <FormGroup>
        <Label htmlFor="new-name">Display name</Label>
        <FormGroup.TextInput
          id="new-name"
          placeholder="e.g. Acme Marketplace"
          autoComplete="off"
          value={name}
          onValueChange={setName}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-slug">Slug (directory name)</Label>
        <FormGroup.TextInput
          id="new-slug"
          placeholder="e.g. acme"
          autoComplete="off"
          pattern="[a-z0-9][a-z0-9_-]{0,63}"
          value={slug}
          onValueChange={setSlug}
          onFocus={handleSlugFocus}
        />
        <FormGroup.Help>
          Lower-case alphanumerics, hyphens, and underscores. 1-64 chars, must start with a letter
          or digit.
        </FormGroup.Help>
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-url">Git URL (https://)</Label>
        <FormGroup.TextInput
          id="new-url"
          placeholder="https://github.com/org/repo.git"
          autoComplete="off"
          value={url}
          onValueChange={setUrl}
        />
        <FormGroup.Help>
          Private repo on a host that requires its own Basic-auth username? Put the username — never
          the token — in the URL: <code>https://x-token-auth@…</code> (Bitbucket access token),{' '}
          <code>https://oauth2@…</code> (GitLab), an account email for a Bitbucket API token. GitHub
          needs none.
        </FormGroup.Help>
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-branch">Branch (optional)</Label>
        <FormGroup.TextInput
          id="new-branch"
          placeholder="main (leave empty for remote HEAD)"
          autoComplete="off"
          value={branch}
          onValueChange={setBranch}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-ref">Pin to tag or commit SHA (optional)</Label>
        <FormGroup.TextInput
          id="new-ref"
          placeholder="e.g. v1.2.3 or a 40-char commit SHA"
          autoComplete="off"
          value={ref}
          onValueChange={setRef}
        />
        <FormGroup.Help>
          Mutually exclusive with Branch. Once set, nightly and manual syncs stay at this exact ref
          even when upstream moves — bump by editing this field.
        </FormGroup.Help>
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-description">Description (optional)</Label>
        <FormGroup.Textarea
          id="new-description"
          autoComplete="off"
          value={description}
          onValueChange={setDescription}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-curator-name">
          Curator full name <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="new-curator-name"
          placeholder="e.g. Jane Doe"
          autoComplete="off"
          value={curatorName}
          onValueChange={setCuratorName}
        />
        <FormGroup.Help>
          The named person accountable for what's in this marketplace. Surfaced on plugin cards and
          detail pages.
        </FormGroup.Help>
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-curator-email">
          Curator email <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="new-curator-email"
          type="email"
          placeholder="e.g. jane.doe@example.com"
          autoComplete="off"
          value={curatorEmail}
          onValueChange={setCuratorEmail}
        />
      </FormGroup>

      <FormGroup>
        <Label htmlFor="new-token">Access token (optional — private repos only)</Label>
        <PasswordInput
          id="new-token"
          placeholder="Leave empty for public repos"
          autoComplete="off"
          allowPasswordToggle
          value={token}
          onValueChange={setToken}
        />
        <FormGroup.Help>
          Stored in <code>$DATA_DIR/state/.env_overlay</code> (chmod 600) on the data volume. Never
          written to the database or committed to git.
        </FormGroup.Help>
      </FormGroup>

      <Button
        type="button"
        variant="primary"
        className="tw:self-start"
        disabled={submitting}
        onClick={handleSubmit}
      >
        {submitting ? 'Registering…' : 'Register'}
      </Button>
    </div>
  )
}
