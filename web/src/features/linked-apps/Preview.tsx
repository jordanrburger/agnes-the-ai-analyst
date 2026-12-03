import { Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import type { Group } from './api'
import type { Server } from './lister'
import { emptied, fullySkipped, keptWords, type FetchState } from './model'
import { pluralize } from '../../patterns/pluralize'
import { useBrand } from '../../brand'

export interface PreviewProps {
  server: Server | undefined
  fetch: FetchState
  draining: boolean
  chosen: Set<string>
  groups: Group[]
  appsPage: boolean
}

function Empty({ title, message }: { title: string; message: string }) {
  return (
    <StateView
      state="empty"
      message={
        <>
          <strong>{title}</strong> {message}
        </>
      }
    />
  )
}

export function Preview({ server, fetch, draining, chosen, groups, appsPage }: PreviewProps) {
  const brand = useBrand()
  if (!server)
    return (
      <Empty
        title="Nothing to show yet"
        message={`Choose a server and read its app list. What you leave on will appear here, exactly as the groups you grant will find it ${appsPage ? 'on their Apps page' : 'in their Library'}.`}
      />
    )
  if (draining)
    return (
      <Empty
        title="One moment"
        message={`Finishing the previous request before ${server.name} can be read.`}
      />
    )
  if (fetch.kind === 'fetching')
    return <Empty title="Reading…" message={`Asking ${server.name} what apps it has.`} />
  if (fetch.kind === 'error')
    return (
      <Empty
        title="Nothing to show yet"
        message="The app list could not be read — step 2 has the details."
      />
    )
  if (fetch.kind === 'idle')
    return (
      <Empty
        title="Not read yet"
        message={`Read ${server.name}’s app list in step 2. What you leave on will appear here.`}
      />
    )
  const result = fetch.result
  const kept = result.apps.length
  if (fullySkipped(result))
    return (
      <Empty
        title="None of them could be read"
        message={`${server.name} listed ${pluralize(result.skipped, 'app', 'apps')}, but the columns did not match what ${brand.full} expects.${kept > 0 ? keptWords(kept) : ''} Step 2 has the details.`}
      />
    )
  if (emptied(result))
    return (
      <Empty
        title="That server now lists no apps"
        message={`${server.name} answered with an empty list.${keptWords(kept)}`}
      />
    )
  if (kept === 0)
    return (
      <Empty
        title="That server lists no apps"
        message={`${server.name} answered, but with nothing in it. There is nothing to publish from here.`}
      />
    )
  const on = result.apps.filter((app) => chosen.has(app.slug))
  if (on.length === 0)
    return (
      <Empty
        title="Every app is switched off"
        message={`All ${kept} of them. Leave at least one on in step 2 — otherwise publishing catalogs nothing.`}
      />
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <BuilderSection number={1} title="Apps" summary={`${on.length} of ${kept} on`}>
        {on.map((app) => (
          <BuilderItem key={app.slug} title={app.name}>
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">Data app</p>
            {app.description && <p className="tw:m-0 tw:text-sm">{app.description}</p>}
          </BuilderItem>
        ))}
      </BuilderSection>
      <BuilderSection number={2} title="Visible to">
        {groups.length > 0 ? (
          <p className="tw:m-0">
            {groups.map((group) => group.display_name || group.name).join(', ')}
          </p>
        ) : (
          <p className="tw:m-0 tw:text-muted-foreground">
            Nobody yet — they would be cataloged and invisible. Grant a group in step 3.
          </p>
        )}
      </BuilderSection>
      <Note tone="neutral">
        {brand.full} catalogs where each app lives and who may open it. It does not host the app or
        proxy traffic to it.
      </Note>
    </div>
  )
}
