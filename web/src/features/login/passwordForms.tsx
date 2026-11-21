import { setSubmitError, useAppForm } from '@keboola/design'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { flashToast } from '../../patterns/toast'
import { follow, passwordApi } from '../password/api'
import { PASSWORD_HELP, checkConfirmation, checkNewPassword } from './passwordChecks'
import { requiredText } from './useNativeForm'

export type PasswordOutcomeMessage = { title: string; message: string }

type Done = (outcome: PasswordOutcomeMessage | null) => void

export function ResetRequestForm({
  api,
  email,
  onDone,
}: {
  api: ApiClient
  email: string
  onDone: Done
}) {
  const client = useMemo(() => passwordApi(api), [api])
  const form = useAppForm({
    defaultValues: { email },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        onDone(follow(await client.requestReset(value.email)))
      } catch (err) {
        setSubmitError(formApi, humanError(err))
      }
    },
  })
  return (
    <form.AppForm>
      <form.FormBody aria-label="Send reset link" className="tw:w-full">
        <form.AppField
          name="email"
          validators={{ onSubmit: requiredText('Enter your email address') }}
        >
          {(field) => (
            <field.TextField
              label="Email address"
              type="email"
              placeholder="you@company.com"
              autoComplete="username"
              autoFocus
            />
          )}
        </form.AppField>
        <form.Subscribe selector={(state) => !state.isDefaultValue && !state.isSubmitting}>
          {(dirty) => <LeaveGuard dirty={dirty} />}
        </form.Subscribe>
        <form.SubmitErrorAlert />
        <form.SubmitButton variant="primary" size="large" block>
          Send reset link
        </form.SubmitButton>
      </form.FormBody>
    </form.AppForm>
  )
}

export function NewPasswordForm({
  api,
  email,
  token,
  next,
  onDone,
}: {
  api: ApiClient
  email: string
  token: string
  next: string
  onDone: Done
}) {
  const client = useMemo(() => passwordApi(api), [api])
  const form = useAppForm({
    defaultValues: { email, password: '', confirm_password: '' },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        const outcome = await client.confirmReset({
          email,
          token,
          password: value.password,
          confirm_password: value.confirm_password,
          next,
        })
        if ('redirect' in outcome && outcome.password_changed) {
          flashToast('Password changed', 'success')
        }
        onDone(follow(outcome))
      } catch (err) {
        setSubmitError(formApi, humanError(err))
      }
    },
  })
  return (
    <form.AppForm>
      <form.FormBody aria-label="Save new password" className="tw:w-full">
        <form.AppField name="email">
          {(field) => (
            <field.TextField label="Email address" type="email" autoComplete="username" readOnly />
          )}
        </form.AppField>
        <form.AppField name="password" validators={{ onSubmit: checkNewPassword }}>
          {(field) => (
            <field.PasswordField
              label="New password"
              autoComplete="new-password"
              allowPasswordToggle
              passwordToggleLabel="New password"
              help={PASSWORD_HELP}
              autoFocus
            />
          )}
        </form.AppField>
        <form.AppField
          name="confirm_password"
          validators={{ onSubmit: checkConfirmation(() => form.getFieldValue('password')) }}
        >
          {(field) => (
            <field.PasswordField
              label="Confirm new password"
              autoComplete="new-password"
              allowPasswordToggle
              passwordToggleLabel="Confirm new password"
            />
          )}
        </form.AppField>
        <form.Subscribe selector={(state) => !state.isDefaultValue && !state.isSubmitting}>
          {(dirty) => <LeaveGuard dirty={dirty} />}
        </form.Subscribe>
        <form.SubmitErrorAlert />
        <form.SubmitButton variant="primary" size="large" block>
          Save password
        </form.SubmitButton>
      </form.FormBody>
    </form.AppForm>
  )
}

export function PasswordSetupForm({
  api,
  brand,
  email,
  token,
  onDone,
}: {
  api: ApiClient
  brand: string
  email: string
  token: string
  onDone: Done
}) {
  const client = useMemo(() => passwordApi(api), [api])
  const form = useAppForm({
    defaultValues: { email, name: '', password: '', confirm_password: '' },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        onDone(
          follow(
            await client.confirmSetup({
              email,
              token,
              name: value.name,
              password: value.password,
              confirm_password: value.confirm_password,
            }),
          ),
        )
      } catch (err) {
        setSubmitError(formApi, humanError(err))
      }
    },
  })
  return (
    <form.AppForm>
      <form.FormBody aria-label="Set up your account" className="tw:w-full">
        <form.AppField name="email">
          {(field) => (
            <field.TextField label="Email address" type="email" autoComplete="username" readOnly />
          )}
        </form.AppField>
        <form.AppField name="name">
          {(field) => (
            <field.TextField
              label="Your name"
              help={`Optional. How your name appears in ${brand}.`}
              autoComplete="name"
              autoFocus
            />
          )}
        </form.AppField>
        <form.AppField name="password" validators={{ onSubmit: checkNewPassword }}>
          {(field) => (
            <field.PasswordField
              label="Password"
              autoComplete="new-password"
              allowPasswordToggle
              passwordToggleLabel="Password"
              help={PASSWORD_HELP}
            />
          )}
        </form.AppField>
        <form.AppField
          name="confirm_password"
          validators={{ onSubmit: checkConfirmation(() => form.getFieldValue('password')) }}
        >
          {(field) => (
            <field.PasswordField
              label="Confirm password"
              autoComplete="new-password"
              allowPasswordToggle
              passwordToggleLabel="Confirm password"
            />
          )}
        </form.AppField>
        <form.Subscribe selector={(state) => !state.isDefaultValue && !state.isSubmitting}>
          {(dirty) => <LeaveGuard dirty={dirty} />}
        </form.Subscribe>
        <form.SubmitErrorAlert />
        <form.SubmitButton variant="primary" size="large" block>
          Finish setup
        </form.SubmitButton>
      </form.FormBody>
    </form.AppForm>
  )
}
