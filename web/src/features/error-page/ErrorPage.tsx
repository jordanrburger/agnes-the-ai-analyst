import { Button, ButtonInline, Collapsible, Textarea } from '@keboola/design'
import { Clock } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import type { PageError } from '../../bootstrap'
import { useBrand } from '../../brand'
import { RequestPackageAccess } from '../package-access/RequestPackageAccess'
import { AppLink } from '../../patterns/AppLink'
import { useCopy } from '../../patterns/useCopy'
import { StateView, type ViewState } from '../../patterns/StateView'
import { CUT_LINK_HINT } from '../artifact-access/cutLink'

const STATE: Record<PageError['tone'], ViewState> = {
  gone: 'not_found',
  locked: 'blocked',
  broken: 'failed',
  wait: 'empty',
}

function linkButton(label: string, href: string, variant: 'primary' | 'secondary') {
  return (
    <Button asChild variant={variant}>
      <AppLink href={href}>{label}</AppLink>
    </Button>
  )
}

export function ErrorPage({ error, api }: { error: PageError; api?: ApiClient }) {
  const reason = error.reason
  let title = error.title
  let message: ReactNode = error.explain
  let action: ReactNode
  if (reason?.kind === 'not_shared') {
    title = 'Not shared with you yet'
    message = (
      <>
        The {reason.object_kind} <b>{reason.name}</b> exists, but isn’t shared with any of your
        groups. Your workspace admins can share it — it takes one grant.
      </>
    )
    action = (
      <>
        {api && reason.request_destination ? (
          <RequestPackageAccess
            api={api}
            slug={reason.name}
            destination={reason.request_destination}
            initial={reason.request}
          />
        ) : (
          <CopyRequest kind={reason.object_kind} name={reason.name} />
        )}
        {linkButton('Back to Library', '/library', 'secondary')}
      </>
    )
  } else if (reason?.kind === 'artifact_unavailable') {
    title = 'You can’t open this artifact'
    message = `It may be private, or it may have been deleted. ${CUT_LINK_HINT} If someone sent you this link, you can request access.`
    action = (
      <>
        {linkButton(
          'Request access',
          `/artifacts-access?share=${encodeURIComponent(reason.share)}`,
          'primary',
        )}
        {linkButton('Go to Artifacts', '/artifacts', 'secondary')}
      </>
    )
  } else if (reason?.kind === 'bridge') {
    message =
      'That’s an admin page — a teammate probably copied their own URL. You can’t open the admin workspace, but the package has a page for you.'
    action = (
      <>
        {linkButton(`Open ${reason.name} →`, reason.href, 'primary')}
        {linkButton('Back to Library', '/library', 'secondary')}
      </>
    )
  } else if (reason?.kind === 'view_as_self') {
    message =
      'There is no view of yourself to open — a view-as carries another person’s access, and yours is what you already have. Pick someone else in the person lens.'
    action = linkButton('Back to People', '/admin/users', 'primary')
  } else if (reason?.kind === 'view_as') {
    message = (
      <>
        Admin pages are unavailable while you are viewing as {reason.target_email} — this mode
        carries their access and never yours, so it cannot reach an admin surface. Use{' '}
        <strong>Exit view-as</strong> at the top of this page to come back to where you started.
      </>
    )
    action = linkButton('Go to their Library', '/library', 'primary')
  } else if (reason?.kind === 'admin_elevation_paused') {
    message =
      'You paused admin mode for this browser, so admin pages refuse. Re-enable it to continue — your access itself is unchanged.'
    action = (
      <>
        {linkButton('Re-enable admin mode', '/settings/access#admin-mode', 'primary')}
        {linkButton('Go home', '/', 'secondary')}
      </>
    )
  } else {
    action = (
      <>
        {linkButton('Go home', '/', 'primary')}
        <Button variant="secondary" onClick={() => window.history.back()}>
          Back
        </Button>
      </>
    )
  }
  const reference =
    error.code >= 500
      ? [error.request_id ? `Reference ${error.request_id}` : null, String(error.code)]
          .filter(Boolean)
          .join(' · ')
      : null
  const hint =
    reference || error.debug ? (
      <>
        {reference ? (
          <p className="tw:m-0" style={{ userSelect: 'all' }}>
            {reference}
          </p>
        ) : null}
        {error.debug ? <DebugDetail debug={error.debug} /> : null}
      </>
    ) : undefined
  return (
    <StateView
      state={STATE[error.tone]}
      size="page"
      icon={error.tone === 'wait' ? <Clock aria-hidden /> : undefined}
      titleAs="h1"
      title={title}
      message={message}
      action={action}
      hint={hint}
    />
  )
}

function CopyRequest({ kind, name }: { kind: string; name: string }) {
  const brand = useBrand()
  const { copy: copyRequest, copied } = useCopy(2200)
  const [revealed, setRevealed] = useState(false)
  const text = `Hi! Could you share the "${name}" ${kind} with me in ${brand.full}? I hit its page but it isn’t granted to any of my groups yet.`
  const copy = () => {
    void copyRequest(text, { failed: null }).then((done) => {
      if (!done) setRevealed(true)
    })
  }
  return (
    <>
      <Button variant="primary" onClick={copy}>
        {copied ? 'Copied ✓' : 'Copy request for your admin'}
      </Button>
      {revealed ? (
        <Textarea
          aria-label="Request for your admin"
          readOnly
          value={text}
          autoFocus
          onFocus={(event) => event.currentTarget.select()}
        />
      ) : null}
    </>
  )
}

function DebugDetail({ debug }: { debug: NonNullable<PageError['debug']> }) {
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>Developer detail (DEBUG=1)</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <p className="tw:m-0">
          <code>{debug.path}</code>
        </p>
        {debug.message ? (
          <p className="tw:m-0">
            <code>{debug.message}</code>
          </p>
        ) : null}
        {debug.traceback ? (
          <pre className="tw:text-left tw:whitespace-pre-wrap tw:text-xs">{debug.traceback}</pre>
        ) : null}
      </Collapsible.Content>
    </Collapsible>
  )
}
