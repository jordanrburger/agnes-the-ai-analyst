import { FormGroup, Label, useAppForm } from '@keboola/design'
import { useBrand } from '../../brand'
import { dateInputValue, syncScheduleFacts } from './format'
import { BRANCH_REF_EXCLUSIVE, reportSubmitError, requiredText } from './formErrors'
import type { Marketplace, UpdateMarketplaceRequest } from './types'

export interface EditSheetProps {
  marketplace: Marketplace
  onSubmit: (payload: UpdateMarketplaceRequest) => Promise<unknown>
}

const FIELDS = new Set([
  'name',
  'url',
  'branch',
  'ref',
  'description',
  'curator_name',
  'curator_email',
  'token',
  'token_expires_at',
])

export function EditSheetBody({ marketplace, onSubmit }: EditSheetProps) {
  const brand = useBrand()
  const form = useAppForm({
    defaultValues: {
      name: marketplace.name || '',
      url: marketplace.url || '',
      branch: marketplace.branch || '',
      ref: marketplace.ref || '',
      description: marketplace.description || '',
      curator_name: marketplace.curator_name || '',
      curator_email: marketplace.curator_email || '',
      token: '',
      token_expires_at: dateInputValue(marketplace.token_expires_at),
      clear_token: false,
    },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      const payload: UpdateMarketplaceRequest = {
        name: value.name.trim(),
        url: value.url.trim(),
        branch: value.branch.trim(),
        ref: value.ref.trim(),
        description: value.description,
        curator_name: value.curator_name.trim(),
        curator_email: value.curator_email.trim(),
      }
      const expiry = value.token_expires_at.trim()
      const storedDay = dateInputValue(marketplace.token_expires_at)
      const expiryChanged = expiry !== storedDay
      if (value.clear_token) {
        payload.token = ''
      } else if (value.token) {
        payload.token = value.token
        payload.token_expires_at = expiryChanged ? expiry || null : marketplace.token_expires_at
      } else if (expiryChanged) {
        payload.token_expires_at = expiry
      }
      try {
        await onSubmit(payload)
      } catch (error) {
        reportSubmitError(formApi, FIELDS, error)
      }
    },
  })

  const facts = syncScheduleFacts(marketplace)

  return (
    <form.AppForm>
      <form.FormBody aria-label="Edit marketplace">
        <form.AppField
          name="name"
          validators={{ onSubmit: requiredText('Display name is required') }}
        >
          {(field) => <field.TextField label="Display name" autoComplete="off" />}
        </form.AppField>

        <form.AppField name="url" validators={{ onSubmit: requiredText('Git URL is required') }}>
          {(field) => <field.TextField label="Git URL (https://)" autoComplete="off" />}
        </form.AppField>

        <form.AppField name="branch">
          {(field) => (
            <field.TextField
              label="Branch"
              placeholder="leave empty for remote HEAD"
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
              label="Pin to tag or commit SHA"
              placeholder="e.g. v1.2.3 or a 40-char commit SHA"
              autoComplete="off"
              help="Mutually exclusive with Branch."
            />
          )}
        </form.AppField>

        <form.AppField name="description">
          {(field) => <field.TextareaField label="Description" autoComplete="off" />}
        </form.AppField>

        <form.AppField
          name="curator_name"
          validators={{ onSubmit: requiredText('Curator full name is required') }}
        >
          {(field) => <field.TextField label="Curator full name" required autoComplete="off" />}
        </form.AppField>

        <form.AppField
          name="curator_email"
          validators={{ onSubmit: requiredText('Curator email is required') }}
        >
          {(field) => (
            <field.TextField label="Curator email" required type="email" autoComplete="off" />
          )}
        </form.AppField>

        <form.Subscribe selector={(state) => state.values.clear_token}>
          {(clearToken) => (
            <form.AppField name="token">
              {(field) => (
                <field.PasswordField
                  label="Access token (leave empty to keep current)"
                  autoComplete="off"
                  allowPasswordToggle
                  disabled={clearToken}
                />
              )}
            </form.AppField>
          )}
        </form.Subscribe>

        <form.Subscribe selector={(state) => state.values.clear_token}>
          {(clearToken) => (
            <form.AppField name="token_expires_at">
              {(field) => (
                <field.TextField
                  label="Token expires on"
                  type="date"
                  autoComplete="off"
                  disabled={clearToken}
                  help="Record the credential's expiry so this page, the CLI and the nightly sync warn 7 days before it stops working. The date counts from the start of that day (UTC). Leave empty if the token never expires."
                />
              )}
            </form.AppField>
          )}
        </form.Subscribe>

        <form.AppField
          name="clear_token"
          listeners={{
            onChange: ({ value }) => {
              if (value) {
                form.setFieldValue('token', '')
                form.setFieldValue('token_expires_at', '')
              }
            },
          }}
        >
          {(field) => (
            <field.CheckboxField>
              Clear the stored token (this marketplace becomes public / unauthenticated)
            </field.CheckboxField>
          )}
        </form.AppField>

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
              : `Bundled content ships with ${brand.full} and is re-seeded on boot; there is no git remote to pull from, so nothing is scheduled.`}
          </FormGroup.Help>
        </FormGroup>

        <form.SubmitErrorAlert />
        <div>
          <form.SubmitButton variant="primary">Save changes</form.SubmitButton>
        </div>
      </form.FormBody>
    </form.AppForm>
  )
}
