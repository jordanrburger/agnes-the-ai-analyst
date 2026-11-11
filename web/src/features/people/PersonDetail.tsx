import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { DetailPage, StateView, type DetailHeader, type DetailSection } from '../../patterns'
import { peopleApi, personKey } from './api'
import { useMyCapabilities } from './CapabilitiesSection'
import { CapabilityDialog, type CapabilityDialogMode } from './CapabilityDialog'
import { CorrectionDialog } from './CorrectionDialog'
import { JobDescriptionDialog } from './JobDescriptionDialog'
import type { DirectoryPerson } from './model'
import { personFacts } from './PersonFacts'
import { personHeader, personSections } from './PersonSections'

export const PERSON_NOT_FOUND = (
  <StateView
    state="not_found"
    message="Nobody with this email is in the directory or has an account."
  />
)

export const PERSON_LOADING = 'Loading this person…'

export function usePersonDetail(id: string, back?: { href: string; label: string } | null) {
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
  const header = (person: DirectoryPerson): DetailHeader => {
    const base = personHeader(person, actions)
    return back === undefined ? base : { ...base, back: back ?? undefined }
  }
  const sections = (person: DirectoryPerson): DetailSection[] => personSections(person, actions)
  const dialogs: ReactNode = (
    <>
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
    </>
  )
  return { query, header, sections, aside: personFacts, dialogs }
}

export function PersonDetail({
  id,
  back,
}: {
  id: string
  back?: { href: string; label: string } | null
}) {
  const detail = usePersonDetail(id, back)
  return (
    <DetailPage<DirectoryPerson>
      query={{ ...detail.query, refetch: () => void detail.query.refetch() }}
      header={detail.header}
      sections={detail.sections}
      aside={detail.aside}
      loading={PERSON_LOADING}
      notFound={PERSON_NOT_FOUND}
    >
      {detail.dialogs}
    </DetailPage>
  )
}
