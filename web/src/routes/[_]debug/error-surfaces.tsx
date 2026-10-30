import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { DetailPage } from '../../patterns'
import {
  ErrorPageLinks,
  ToastSpecimens,
  TranscriptSpecimens,
  UploadSpecimens,
} from '../../features/debug-error-surfaces/Specimens'

export const Route = createFileRoute('/_debug/error-surfaces')({
  component: ErrorSurfacesRoute,
})

const LOADED = { data: true, isPending: false, isError: false }

function ErrorSurfacesRoute() {
  const { bootstrap } = Route.useRouteContext()
  const instance = bootstrap.instance
  const brand = instance.brand_short ?? instance.brand

  useEffect(() => {
    document.title = `Error surfaces — ${instance.name || 'AI Harness'}`
  }, [instance.name])

  return (
    <DetailPage<boolean>
      query={LOADED}
      header={() => ({
        eyebrow: 'Debug',
        title: 'Error surfaces',
        subtitle:
          'Every message below is built by the chat client’s own copy (errorCopy.ts) and drawn by the component chat draws it with, from the (kind, message) or (status, detail) shown above it. Change either and this page changes with it.',
      })}
      sections={() => [
        {
          id: 'transcript',
          title: 'In the transcript',
          description:
            'What a reader sees when a turn ends early. The tone is chatErrorTone()’s verdict: only a genuine failure is red; a rate limit, a restart or a spent budget resolves by waiting or by something the reader can do, so those read amber.',
          body: <TranscriptSpecimens brand={brand} />,
        },
        {
          id: 'upload',
          title: 'In an upload dialog',
          description:
            'dataUploadError() against an API error with that status and body. A refusal carrying a structured body, every rate limit and cap, used to render “[object Object]” here.',
          body: <UploadSpecimens brand={brand} />,
        },
        {
          id: 'toast',
          title: 'As a toast',
          description: 'The row actions (pin, rename, delete) and the attachment queue use this.',
          body: <ToastSpecimens brand={brand} />,
        },
        {
          id: 'pages',
          title: 'The full-page errors',
          description:
            'Those live on the error page itself, reachable directly; this list keeps the whole set one click away.',
          body: <ErrorPageLinks />,
        },
      ]}
      loading="Loading error surfaces…"
      notFound={null}
    />
  )
}
