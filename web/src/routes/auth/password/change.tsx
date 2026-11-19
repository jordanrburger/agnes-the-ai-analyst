import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { passwordApi, requireMatch } from '../../../features/password/api'
import { Note } from '../../../patterns'
import { FormPage, type FormSection } from '../../../patterns/FormPage'
import { toast } from '../../../patterns/toast'
import { handoff } from '../../__root'

export const Route = createFileRoute('/auth/password/change')({
  component: PasswordChangeRoute,
})

const PROFILE = { href: '/settings/profile', label: 'Back to Settings' }

function PasswordChangeRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => passwordApi(api), [api])
  const loaded = bootstrap.password !== undefined
  const hasPassword = bootstrap.password?.has_password ?? false
  const query = { data: hasPassword, isPending: !loaded, isError: false }

  useEffect(() => {
    if (!loaded) handoff.go(window.location.pathname + window.location.search)
  }, [loaded])

  const changeSection: FormSection = {
    id: 'change',
    title: 'New password',
    fields: [
      { kind: 'secret', name: 'current_password', label: 'Current password', state: 'unset' },
      {
        kind: 'secret',
        name: 'new_password',
        label: 'New password',
        state: 'unset',
        placeholder: 'Create a strong password',
        help: 'At least 8 characters, not counting spaces at the start or end.',
      },
      {
        kind: 'secret',
        name: 'confirm_password',
        label: 'Confirm new password',
        state: 'unset',
        placeholder: 'Re-enter your new password',
      },
    ],
    values: {},
    submitLabel: 'Change password',
    onSubmit: async (values) => {
      const next = String(values.new_password ?? '')
      requireMatch(next, String(values.confirm_password ?? ''), 'New passwords do not match.')
      await client.change({
        current_password: String(values.current_password ?? ''),
        new_password: next,
      })
      toast.success('Password changed.')
    },
  }

  return (
    <FormPage<boolean>
      query={query}
      header={(has) => ({
        title: 'Change password',
        subtitle: has ? 'Enter your current password and choose a new one.' : undefined,
        back: PROFILE,
      })}
      notes={(has) =>
        has ? null : (
          <Note tone="neutral">
            This account signs in through single sign-on and has no password to change.
          </Note>
        )
      }
      sections={(has) => (has ? [changeSection] : [])}
      loading="Loading password form"
    />
  )
}
