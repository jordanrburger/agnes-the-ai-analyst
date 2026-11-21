import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { useLoginOptions } from '../../features/login/api'
import {
  EmailLinkForm,
  MagicLinkSentBody,
  magicLinkHead,
} from '../../features/login/EmailLinkSignIn'
import type { MagicLinkSent } from '../../features/login/emailLink'
import { validateLoginSearch } from '../../features/login/search'
import { SignInPage } from '../../patterns/SignInPage'
import { searchFlag } from '../../searchParams'

export const Route = createFileRoute('/login/email')({
  validateSearch: (raw: Record<string, unknown>) => ({
    ...validateLoginSearch(raw),
    ...(searchFlag(raw.sent) ? { sent: true } : {}),
  }),
  component: EmailLoginRoute,
})

function EmailLoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', sent = false } = Route.useSearch()
  const options = useLoginOptions(api, next, '')
  const [result, setResult] = useState<MagicLinkSent | null>(null)
  const done = Boolean(result) || sent
  const head = magicLinkHead(result, done, bootstrap.instance.name || 'Agnes')
  return (
    <SignInPage
      loading={options.isPending}
      view={done ? 'sent' : 'form'}
      title={head.title}
      description={head.description}
      error={
        options.isError
          ? 'Sign-in options could not be loaded. Reload the page to try again.'
          : null
      }
    >
      {done ? (
        <MagicLinkSentBody result={result} onRetry={() => setResult(null)} />
      ) : (
        <EmailLinkForm
          api={api}
          next={options.data?.next ?? ''}
          allowedDomains={options.data?.allowed_domains ?? []}
          onSent={setResult}
        />
      )}
    </SignInPage>
  )
}
