import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { follow, passwordApi, searchString } from '../../../features/password/api'
import { Note } from '../../../patterns'
import { FormPage, type FormSection } from '../../../patterns/FormPage'
import { flashToast } from '../../../patterns/toast'

export const Route = createFileRoute('/auth/password/reset')({
  component: PasswordResetRoute,
})

const LOGIN = { href: '/login/password', label: 'Back to Login' }

interface ResetLink {
  email: string
  token: string
  forced: boolean
  next: string
}

function PasswordResetRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const client = useMemo(() => passwordApi(api), [api])
  const [done, setDone] = useState<{ title: string; message: string } | null>(null)
  const email = searchString(search, 'email')
  const token = searchString(search, 'token')
  const link: ResetLink | null =
    email && token
      ? {
          email,
          token,
          forced: searchString(search, 'reason') === 'must_change',
          next: searchString(search, 'next'),
        }
      : null
  const query = { data: link, isPending: false, isError: false }

  const requestSection = (): FormSection => ({
    id: 'request',
    title: 'Reset link',
    fields: [
      {
        kind: 'text',
        type: 'email',
        name: 'email',
        label: 'Email Address',
        placeholder: 'your@email.com',
        required: true,
      },
    ],
    values: { email },
    submitLabel: 'Send Reset Link',
    onSubmit: async (values) => {
      setDone(follow(await client.requestReset(String(values.email ?? ''))))
    },
  })

  const resetSection = (reset: ResetLink): FormSection => ({
    id: 'reset',
    title: 'New password',
    fields: [
      {
        kind: 'readonly',
        name: 'email',
        label: 'Email',
        value: reset.email,
        autoComplete: 'username',
      },
      {
        kind: 'secret',
        name: 'password',
        label: 'New password',
        state: 'unset',
        placeholder: 'Create a strong password',
        help: 'At least 8 characters, not counting spaces at the start or end.',
      },
      {
        kind: 'secret',
        name: 'confirm_password',
        label: 'Confirm password',
        state: 'unset',
        placeholder: 'Re-enter your password',
      },
    ],
    values: {},
    submitLabel: 'Reset Password',
    onSubmit: async (values) => {
      const outcome = await client.confirmReset({
        email: reset.email,
        token: reset.token,
        password: String(values.password ?? ''),
        confirm_password: String(values.confirm_password ?? ''),
        next: reset.next,
      })
      if ('redirect' in outcome && outcome.password_changed) {
        flashToast('Password changed', 'success')
      }
      setDone(follow(outcome))
    },
  })

  return (
    <FormPage<ResetLink | null>
      query={query}
      header={(reset) => ({
        title: reset
          ? reset.forced
            ? 'Choose Your Password'
            : 'Reset Your Password'
          : 'Forgot Your Password?',
        subtitle: reset
          ? reset.forced
            ? 'You signed in with a one-time password that was set for you. Choose your own password to finish signing in.'
            : 'Enter a new password for your account.'
          : "Enter your email address and we'll send you a link to reset your password.",
        back: LOGIN,
      })}
      notes={() =>
        done ? (
          <Note tone="neutral" heading={done.title}>
            {done.message}
          </Note>
        ) : null
      }
      sections={(reset) => (done ? [] : [reset ? resetSection(reset) : requestSection()])}
      loading="Loading reset form"
      width="narrow"
    />
  )
}
