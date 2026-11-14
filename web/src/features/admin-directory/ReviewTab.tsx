import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { AppLink, IndexSection, ResourceName, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { useUrlSearchTerm } from '../../patterns/listState'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { personHref } from '../people/model'
import { ADMIN_DIRECTORY_KEY, directoryFailure, sourcesKey } from './api'
import {
  differences,
  differencesKey,
  linkPerson,
  releaseEdit,
  unmatched,
  unmatchedKey,
  valueText,
  type DirectoryDifference,
  type UnmatchedPerson,
} from './reviewApi'

const FIELD_WORDS: Record<string, string> = {
  manager_email: 'Manager',
  unit: 'Unit',
  title: 'Title',
  name: 'Name',
}

export const fieldLabel = (field: string): string => FIELD_WORDS[field] ?? field

const differenceKey = (row: DirectoryDifference) => `${row.email}:${row.field}`

function DifferenceActions({ row }: { row: DirectoryDifference }) {
  const queryClient = useQueryClient()
  const release = useMutation({
    mutationFn: () => releaseEdit(row.email, row.field),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success(
        `Released the admin edit of ${fieldLabel(row.field).toLowerCase()} for ${row.email}. The sources speak for it again.`,
      )
      void queryClient.invalidateQueries({ queryKey: differencesKey })
      void queryClient.invalidateQueries({ queryKey: sourcesKey })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (error) => toast.error(directoryFailure(error)),
  })
  return (
    <Button
      type="button"
      size="small"
      variant="secondary"
      isLoading={release.isPending}
      onClick={() => release.mutate()}
    >
      Release
    </Button>
  )
}

const DIFFERENCE_COLUMNS: Column<DirectoryDifference>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row) => <AppLink href={personHref(row.email)}>{row.email}</AppLink>,
  },
  { id: 'field', header: 'Field', cell: (row) => fieldLabel(row.field), col: { width: '140px' } },
  {
    id: 'admin',
    header: 'Admin edit',
    cell: (row) => valueText(row.admin_value),
    col: { width: '240px' },
  },
  {
    id: 'source',
    header: 'Source says',
    cell: (row) => (
      <ResourceName
        title={valueText(row.source_value)}
        meta={row.source ? `from ${row.source}` : 'no source speaks for it'}
      />
    ),
    col: { width: '240px' },
    compact: 'hide',
  },
  {
    id: 'release',
    header: '',
    cell: (row) => <DifferenceActions row={row} />,
    col: { width: '120px' },
  },
]

export function DifferencesSection() {
  const { term, setTerm } = useUrlSearchTerm('differences')
  const found = useQuery({ queryKey: differencesKey, queryFn: differences })
  const query = { ...found, data: found.data?.data }
  return (
    <IndexSection
      anchorId="differences"
      title="Differs from source"
      meta="Admin edits whose value is not what the sources say. Release one and the field follows the sources again."
      query={query}
      toolbarLabel="Search differences"
      search={{
        label: 'Search differences',
        placeholder: 'Search by person or field…',
        value: term,
        onChange: setTerm,
        searchText: (row) => [row.email, fieldLabel(row.field)],
      }}
      count={{ noun: 'difference' }}
      empty={<NothingToReview text="No admin edit differs from what the sources say." />}
      nothingFound="No differences match this search."
      body={{
        columns: DIFFERENCE_COLUMNS,
        rowKey: differenceKey,
        messages: {
          loading: 'Loading differences…',
          empty: '',
          failed: 'The differences did not load. Reload the page to try again.',
        },
      }}
    />
  )
}

function NothingToReview({ text }: { text: string }) {
  return <p className="tw:m-0 tw:py-4 tw:text-sm">{text}</p>
}

function LinkActions({ row }: { row: UnmatchedPerson }) {
  const queryClient = useQueryClient()
  const link = useMutation({
    mutationFn: (userId: string) => linkPerson(row.person_id, userId),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success(`Linked ${row.email} to the account.`)
      void queryClient.invalidateQueries({ queryKey: unmatchedKey })
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (error) => toast.error(directoryFailure(error)),
  })
  const candidates = row.candidates ?? []
  if (candidates.length === 0) return <>No account to link</>
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-2">
      {candidates.map((candidate) => (
        <Button
          key={candidate.user_id}
          type="button"
          size="small"
          variant="secondary"
          disabled={link.isPending}
          onClick={() => link.mutate(candidate.user_id)}
        >
          {`Link to ${candidate.name || candidate.email}`}
        </Button>
      ))}
    </div>
  )
}

const UNMATCHED_COLUMNS: Column<UnmatchedPerson>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row) => (
      <ResourceName
        title={row.name || row.email}
        meta={[row.email, row.source ? `from ${row.source}` : null].filter(Boolean).join(' · ')}
      />
    ),
  },
  {
    id: 'reason',
    header: 'Why',
    cell: (row) => row.reason ?? 'More than one account could be this person',
    col: { width: '280px' },
    compact: 'hide',
  },
  { id: 'link', header: 'Link', cell: (row) => <LinkActions row={row} />, col: { width: '320px' } },
]

export function UnmatchedSection() {
  const { term, setTerm } = useUrlSearchTerm('unmatched')
  const found = useQuery({ queryKey: unmatchedKey, queryFn: unmatched, retry: false })
  if (found.isSuccess && found.data === null) return null
  const query = { ...found, data: found.data?.data }
  return (
    <IndexSection
      anchorId="unmatched"
      title="Unmatched"
      meta="People the directory could not tie to exactly one account. Link one yourself; nothing is merged for you."
      query={query}
      toolbarLabel="Search unmatched people"
      search={{
        label: 'Search unmatched people',
        placeholder: 'Search by name or email…',
        value: term,
        onChange: setTerm,
        searchText: (row) => [row.email, row.name ?? ''],
      }}
      count={{ noun: 'person' }}
      empty={<NothingToReview text="Every person in the directory is matched to an account." />}
      nothingFound="Nobody unmatched matches this search."
      body={{
        columns: UNMATCHED_COLUMNS,
        rowKey: (row) => row.person_id,
        messages: {
          loading: 'Loading unmatched people…',
          empty: '',
          failed: 'The unmatched people did not load. Reload the page to try again.',
        },
      }}
    />
  )
}

export function CorrectionReports({ children }: { children: ReactNode }) {
  return (
    <SectionCard
      id="correction-reports"
      title="Correction reports"

      description="Apply writes the proposal as an admin edit; Decline closes the report."
    >
      {children}
    </SectionCard>
  )
}
