import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { ApiError } from '../../../api/errors'
import { confirmMagicLink } from '../../../features/login/emailLink'
import { searchString } from '../../../features/password/api'
import { Note } from '../../../patterns'
import { FormPage, type FormSection } from '../../../patterns/FormPage'

export const Route = createFileRoute('/auth/email/verify')({
  component: EmailVerifyRoute,
})

interface SignInLink {
  email: string
  token: string
  next: string
}

function EmailVerifyRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const [unusable, setUnusable] = useState(false)
  const email = searchString(search, 'email')
  const next = searchString(search, 'next')
  const nextQuery = next ? `?next=${encodeURIComponent(next)}` : ''
  const token = searchString(search, 'token')
  const link: SignInLink | null = email && token ? { email, token, next } : null
  const query = { data: link, isPending: false, isError: false }

  const signInSection = (signIn: SignInLink): FormSection => ({
    id: 'sign-in',
    title: 'Sign-in link',
    fields: [
      {
        kind: 'readonly',
        name: 'email',
        label: 'Email Address',
        value: signIn.email,
        autoComplete: 'username',
      },
    ],
    values: {},
    submitLabel: 'Sign In',
    onSubmit: async () => {
      try {
        const { redirect } = await confirmMagicLink(api, signIn)
        window.location.assign(redirect)
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) setUnusable(true)
        else throw err
      }
    },
  })

  return (
    <FormPage<SignInLink | null>
      query={query}
      header={() => ({
        title: `Sign In to ${bootstrap.instance.name}`,
        subtitle: 'Continue only if you asked for this link and the address below is yours.',
        back: { href: `/login${nextQuery}`, label: 'Back to Login' },
      })}
      notes={(signIn) =>
        unusable || !signIn ? (
          <Note
            tone="warn"
            heading="This sign-in link can't be used"
            actions={[{ label: 'Request a new link', href: `/login/email${nextQuery}` }]}
          >
            It has expired or was already used. Request a new link to sign in.
          </Note>
        ) : null
      }
      sections={(signIn) => (signIn && !unusable ? [signInSection(signIn)] : [])}
      loading="Loading sign-in link"
      width="narrow"
    />
  )
}
