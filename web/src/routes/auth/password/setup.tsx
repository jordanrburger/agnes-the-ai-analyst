import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { follow, passwordApi, searchString } from '../../../features/password/api'
import { Note } from '../../../patterns'
import { FormPage, type FormSection } from '../../../patterns/FormPage'

export const Route = createFileRoute('/auth/password/setup')({
  component: PasswordSetupRoute,
})

const LOGIN = { href: '/login/password', label: 'Back to Login' }

interface SetupLink {
  email: string
  token: string
}

function PasswordSetupRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const client = useMemo(() => passwordApi(api), [api])
  const [done, setDone] = useState<{ title: string; message: string } | null>(null)
  const link: SetupLink = {
    email: searchString(search, 'email'),
    token: searchString(search, 'token'),
  }
  const query = { data: link, isPending: false, isError: false }

  const setupSection = (setup: SetupLink): FormSection => ({
    id: 'setup',
    title: 'Your account',
    fields: [
      {
        kind: 'readonly',
        name: 'email',
        label: 'Email',
        value: setup.email,
        autoComplete: 'username',
      },
      { kind: 'text', name: 'name', label: 'Your Name (optional)', placeholder: 'John Doe' },
      {
        kind: 'secret',
        name: 'password',
        label: 'Password',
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
    values: { name: '' },
    submitLabel: 'Set password',
    onSubmit: async (values) => {
      setDone(
        follow(
          await client.confirmSetup({
            email: setup.email,
            token: setup.token,
            name: String(values.name ?? ''),
            password: String(values.password ?? ''),
            confirm_password: String(values.confirm_password ?? ''),
          }),
        ),
      )
    },
  })

  return (
    <FormPage<SetupLink>
      query={query}
      header={() => ({
        title: 'Set Up Your Account',
        subtitle: 'Create a password to complete your account setup.',
        back: LOGIN,
      })}
      notes={() =>
        done ? (
          <Note tone="neutral" heading={done.title} action={LOGIN}>
            {done.message}
          </Note>
        ) : null
      }
      sections={(setup) => (done ? [] : [setupSection(setup)])}
      loading="Loading account setup"
      width="narrow"
    />
  )
}
