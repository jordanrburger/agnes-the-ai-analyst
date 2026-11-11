import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { DetailPage, StateView } from '../../patterns'
import { peopleApi, personKey } from '../../features/people/api'
import { useMyCapabilities } from '../../features/people/CapabilitiesSection'
import { CapabilityDialog, type CapabilityDialogMode } from '../../features/people/CapabilityDialog'
import { CorrectionDialog } from '../../features/people/CorrectionDialog'
import { JobDescriptionDialog } from '../../features/people/JobDescriptionDialog'
import { personName, type DirectoryPerson } from '../../features/people/model'
import { personFacts } from '../../features/people/PersonFacts'
import { personHeader, personSections } from '../../features/people/PersonSections'

export const Route = createFileRoute('/people/$id')({
  component: PersonRoute,
})

function PersonRoute() {
  const { id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const [editing, setEditing] = useState(false)
  const [reporting, setReporting] = useState(false)
  const [capabilityDialog, setCapabilityDialog] = useState<CapabilityDialogMode | null>(null)
  const query = useQuery({ queryKey: personKey(id), queryFn: () => peopleApi.person(id) })
  const myCapabilities = useMyCapabilities(query.data?.is_self === true)
  const actions = {
    onEditJobDescription: () => setEditing(true),
    onReportCorrection: () => setReporting(true),
    myCapabilities,
    onCapabilityDialog: setCapabilityDialog,
  }

  useEffect(() => {
    if (query.data)
      document.title = `${personName(query.data)} — People — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<DirectoryPerson>
      query={{ ...query, refetch: () => void query.refetch() }}
      header={(person) => personHeader(person, actions)}
      sections={(person) => personSections(person, actions)}
      aside={personFacts}
      loading="Loading this person…"
      notFound={
        <StateView
          state="not_found"
          message="Nobody with this email is in the directory or has an account."
        />
      }
    >
      <JobDescriptionDialog open={editing} onClose={() => setEditing(false)} />
      {query.data && capabilityDialog && (
        <CapabilityDialog
          mode={capabilityDialog}
          agents={query.data.agents.filter((agent) => agent.mine)}
          onClose={() => setCapabilityDialog(null)}
        />
      )}
      {query.data && (
        <CorrectionDialog
          person={query.data}
          open={reporting}
          onClose={() => setReporting(false)}
        />
      )}
    </DetailPage>
  )
}
