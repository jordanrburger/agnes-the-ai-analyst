import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { signInName, useLoginOptions } from '../../features/login/api'
import {
  EmailLinkForm,
  MagicLinkSentBody,
  magicLinkHead,
} from '../../features/login/EmailLinkSignIn'
import type { MagicLinkSent } from '../../features/login/emailLink'
import { validateLoginSearch } from '../../features/login/search'
import { SignInPage } from '../../patterns/SignInPage'
import { searchFlag } from '../../searchParams'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/login/email')({
  validateSearch: (raw: Record<string, unknown>) => ({
    ...validateLoginSearch(raw),
    ...(searchFlag(raw.sent) ? { sent: true } : {}),
  }),
  component: EmailLoginRoute,
})

function EmailLoginRoute() {
  const { api } = Route.useRouteContext()
  const { next = '', sent = false, error = '' } = useValidatedSearch(Route)
  const options = useLoginOptions(api, next, error)
  const [result, setResult] = useState<MagicLinkSent | null>(null)
  const done = Boolean(result) || sent
  const head = magicLinkHead(result, done, signInName(options.data))
  return (
    <SignInPage
      loading={options.isPending}
      logoSvg={options.data?.logo_svg ?? ''}
      view={done ? 'sent' : 'form'}
      title={head.title}
      description={head.description}
      error={
        options.isError
          ? 'Sign-in options could not be loaded. Reload the page to try again.'
          : done
            ? null
            : (options.data?.error ?? null)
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
          otherWays={!options.data || options.data.providers.length > 1}
        />
      )}
    </SignInPage>
  )
}
