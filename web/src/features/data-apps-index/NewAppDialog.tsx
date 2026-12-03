import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { placeErrors } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { useBrand } from '../../brand'
import { DialogShell } from '../../patterns/DialogShell'

type CreateAppBody = components['schemas']['CreateDataAppRequest']

export type NewAppKind = 'hosted' | 'linked'

export const newAppHint = (brandName: string) =>
  `${brandName} hosts it for you. Build it with ${brandName}, or push your own code.`
export const LINK_APP_HINT =
  'Lists an app that already runs elsewhere, such as a BI report, so people find it here.'

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{0,38}[a-z0-9]$/

export function slugFromName(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40)
    .replace(/-+$/g, '')
}

function isHttpUrl(value: string): boolean {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch {
    return false
  }
}

export function NewAppDialog({
  api,
  kind,
  onClose,
  onCreated,
}: {
  api: ApiClient
  kind: NewAppKind | null
  onClose: () => void
  onCreated: (slug: string) => void
}) {
  const brand = useBrand()
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugEdited, setSlugEdited] = useState(false)
  const [url, setUrl] = useState('')
  const [description, setDescription] = useState('')
  const linked = kind === 'linked'

  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/data-apps', {
          body: (linked
            ? {
                slug,
                name: name.trim(),
                description,
                repo_mode: 'linked',
                external_url: url.trim(),
              }
            : {
                slug,
                name: name.trim(),
                description,
                repo_mode: 'internal',
              }) as unknown as CreateAppBody,
        }),
      ),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => onCreated(slug),
  })

  const reset = () => {
    setName('')
    setSlug('')
    setSlugEdited(false)
    setUrl('')
    setDescription('')
    create.reset()
  }
  const dismiss = () => {
    reset()
    onClose()
  }
  const server = placeErrors(create.error, {
    name: ['invalid_name'],
    slug: ['slug_exists', 'invalid_slug', 'reserved_slug'],
    external_url: ['external_url_required', 'invalid_external_url'],
    description: ['invalid_description'],
  })
  const slugValid = SLUG_PATTERN.test(slug)
  const ready = name.trim() !== '' && slugValid && (!linked || isHttpUrl(url.trim()))

  return (
    <DialogShell
      open={kind !== null}
      title={linked ? 'Link an external app' : 'New app'}
      body={
        linked
          ? `For something that already runs elsewhere, such as a BI report or an internal tool. ${brand.full} lists it and controls who can find it; it hosts nothing for it.`
          : `${brand.full} hosts this app, from a small tool to a full application. It starts empty with its own git repository: build it with ${brand.full}, or push your own code, then deploy.`
      }
      initialFocusId="new-app-name"
      error={server.rest}
      onDismiss={dismiss}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={dismiss}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={!ready || create.isPending ? 'secondary' : 'primary'}
            disabled={create.isPending}
            disabledReason={
              name.trim() === ''
                ? 'Enter a name.'
                : !slugValid
                  ? 'Enter a valid slug: lowercase letters, digits and hyphens.'
                  : ready
                    ? undefined
                    : 'Enter the app’s address, starting with http:// or https://.'
            }
            onClick={() => create.mutate()}
          >
            {create.isPending ? 'Creating…' : 'Create'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('name') ? 'error' : 'default'}>
        <Label htmlFor="new-app-name">Name</Label>
        <TextInput
          id="new-app-name"
          value={name}
          placeholder="Sales dashboard"
          onValueChange={(next) => {
            setName(next)
            if (!slugEdited) setSlug(slugFromName(next))
          }}
        />
        {server.at('name') && <FormGroup.Error role="alert">{server.at('name')}</FormGroup.Error>}
      </FormGroup>
      <FormGroup state={server.at('slug') ? 'error' : 'default'}>
        <Label htmlFor="new-app-slug">Slug</Label>
        <TextInput
          id="new-app-slug"
          value={slug}
          placeholder="sales-dashboard"
          onValueChange={(next) => {
            setSlugEdited(true)
            setSlug(next)
          }}
        />
        {slug !== '' && !slugValid && (
          <FormGroup.Error>
            Use 2 to 40 lowercase letters, digits and hyphens, not starting or ending with a hyphen.
          </FormGroup.Error>
        )}
        {server.at('slug') && <FormGroup.Error role="alert">{server.at('slug')}</FormGroup.Error>}
      </FormGroup>
      {linked && (
        <FormGroup state={server.at('external_url') ? 'error' : 'default'}>
          <Label htmlFor="new-app-url">Address</Label>
          <TextInput
            id="new-app-url"
            value={url}
            placeholder="https://bi.example.com/report"
            onValueChange={setUrl}
          />
          {url !== '' && !isHttpUrl(url.trim()) && (
            <FormGroup.Error>Enter a full http(s) address.</FormGroup.Error>
          )}
          {server.at('external_url') && (
            <FormGroup.Error role="alert">{server.at('external_url')}</FormGroup.Error>
          )}
        </FormGroup>
      )}
      <FormGroup state={server.at('description') ? 'error' : 'default'}>
        <Label htmlFor="new-app-description">Description</Label>
        <TextInput
          id="new-app-description"
          value={description}
          placeholder="What the app is for"
          onValueChange={setDescription}
        />
        {server.at('description') && (
          <FormGroup.Error role="alert">{server.at('description')}</FormGroup.Error>
        )}
      </FormGroup>
    </DialogShell>
  )
}
