import { useAppForm } from '@keboola/design'
import { BRANCH_REF_EXCLUSIVE, reportSubmitError, requiredText } from './formErrors'
import type { CreateMarketplaceRequest } from './types'

export interface CreateSheetProps {
  onSubmit: (payload: CreateMarketplaceRequest) => Promise<unknown>
}

const FIELDS = new Set([
  'name',
  'slug',
  'url',
  'branch',
  'ref',
  'description',
  'curator_name',
  'curator_email',
  'token',
  'token_expires_at',
])

function deriveSlug(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
}

export function CreateSheetBody({ onSubmit }: CreateSheetProps) {
  const form = useAppForm({
    defaultValues: {
      name: '',
      slug: '',
      url: '',
      branch: '',
      ref: '',
      description: '',
      curator_name: '',
      curator_email: '',
      token: '',
      token_expires_at: '',
    },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        await onSubmit({
          name: value.name.trim(),
          slug: value.slug.trim().toLowerCase(),
          url: value.url.trim(),
          branch: value.branch.trim() || null,
          ref: value.ref.trim() || null,
          description: value.description.trim() || null,
          curator_name: value.curator_name.trim(),
          curator_email: value.curator_email.trim(),
          token: value.token || null,
          token_expires_at: value.token && value.token_expires_at ? value.token_expires_at : null,
        })
      } catch (error) {
        reportSubmitError(formApi, FIELDS, error)
      }
    },
  })

  return (
    <form.AppForm>
      <form.FormBody aria-label="Add marketplace">
        <p>
          Register a git repository. It will be cloned into{' '}
          <code>$DATA_DIR/marketplaces/&lt;slug&gt;/</code> and fast-forwarded every night at 03:00
          UTC.
        </p>

        <form.AppField
          name="name"
          validators={{ onSubmit: requiredText('Display name is required') }}
        >
          {(field) => (
            <field.TextField
              label="Display name"
              placeholder="e.g. Acme Marketplace"
              autoComplete="off"
            />
          )}
        </form.AppField>

        <form.AppField name="slug" validators={{ onSubmit: requiredText('Slug is required') }}>
          {(field) => (
            <field.TextField
              label="Slug (directory name)"
              placeholder="e.g. acme"
              autoComplete="off"
              pattern="[a-z0-9][a-z0-9_-]{0,63}"
              onFocus={() => {
                if (field.state.meta.isTouched || field.state.value) return
                field.handleChange(deriveSlug(form.getFieldValue('name')))
              }}
              help="Lower-case alphanumerics, hyphens, and underscores. 1-64 chars, must start with a letter or digit."
            />
          )}
        </form.AppField>

        <form.AppField name="url" validators={{ onSubmit: requiredText('Git URL is required') }}>
          {(field) => (
            <field.TextField
              label="Git URL (https://)"
              placeholder="https://github.com/org/repo.git"
              autoComplete="off"
              help={
                <>
                  Private repo on a host that requires its own Basic-auth username? Put the username
                  — never the token — in the URL: <code>https://x-token-auth@…</code> (Bitbucket
                  access token), <code>https://oauth2@…</code> (GitLab), an account email for a
                  Bitbucket API token. GitHub needs none.
                </>
              }
            />
          )}
        </form.AppField>

        <form.AppField name="branch">
          {(field) => (
            <field.TextField
              label="Branch (optional)"
              placeholder="main (leave empty for remote HEAD)"
              autoComplete="off"
            />
          )}
        </form.AppField>

        <form.AppField
          name="ref"
          validators={{
            onSubmit: ({ value, fieldApi }) =>
              value.trim() && fieldApi.form.getFieldValue('branch').trim()
                ? BRANCH_REF_EXCLUSIVE
                : undefined,
          }}
        >
          {(field) => (
            <field.TextField
              label="Pin to tag or commit SHA (optional)"
              placeholder="e.g. v1.2.3 or a 40-char commit SHA"
              autoComplete="off"
              help="Mutually exclusive with Branch. Once set, nightly and manual syncs stay at this exact ref even when upstream moves — bump by editing this field."
            />
          )}
        </form.AppField>

        <form.AppField name="description">
          {(field) => <field.TextareaField label="Description (optional)" autoComplete="off" />}
        </form.AppField>

        <form.AppField
          name="curator_name"
          validators={{ onSubmit: requiredText('Curator full name is required') }}
        >
          {(field) => (
            <field.TextField
              label="Curator full name"
              required
              placeholder="e.g. Jane Doe"
              autoComplete="off"
              help="The named person accountable for what's in this marketplace. Surfaced on plugin cards and detail pages."
            />
          )}
        </form.AppField>

        <form.AppField
          name="curator_email"
          validators={{ onSubmit: requiredText('Curator email is required') }}
        >
          {(field) => (
            <field.TextField
              label="Curator email"
              required
              type="email"
              placeholder="e.g. jane.doe@example.com"
              autoComplete="off"
            />
          )}
        </form.AppField>

        <form.AppField name="token">
          {(field) => (
            <field.PasswordField
              label="Access token (optional — private repos only)"
              placeholder="Leave empty for public repos"
              autoComplete="off"
              allowPasswordToggle
              help={
                <>
                  Stored in the instance vault (or <code>$DATA_DIR/state/.env_overlay</code> on a
                  keyless instance). Never written to the database or committed to git. Use a
                  credential owned by a shared or bot account, not a person.
                </>
              }
            />
          )}
        </form.AppField>

        <form.AppField name="token_expires_at">
          {(field) => (
            <field.TextField
              label="Token expires on"
              type="date"
              autoComplete="off"
              help="Record the credential's expiry so this page, the CLI and the nightly sync warn 7 days before it stops working. The date counts from the start of that day (UTC). Leave empty if the token never expires."
            />
          )}
        </form.AppField>

        <form.SubmitErrorAlert />
        <div>
          <form.SubmitButton variant="primary">Register</form.SubmitButton>
        </div>
      </form.FormBody>
    </form.AppForm>
  )
}
