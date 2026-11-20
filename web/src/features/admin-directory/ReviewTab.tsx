import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  AppLink,
  ConfirmAction,
  IndexSection,
  ResourceName,
  Timestamp,
  type Column,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { useUrlSearchTerm } from '../../patterns/listState'
import type { PersonOption } from '../../patterns/PersonPicker'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { personHref } from '../people/model'
import {
  ADMIN_DIRECTORY_KEY,
  directoryFailure,
  identityFailure,
  identitySettled,
  sourcesKey,
} from './api'
import { DirectoryPersonPicker } from './DirectoryPersonPicker'
import { StackedName } from './StackedName'
import { useUrlParam } from './useUrlParam'
import { LinkRecordDialog, PersonDialog } from './IdentityDialogs'
import {
  departed,
  departedKey,
  differences,
  differencesKey,
  linkRecord,
  releaseEdit,
  unlinkRecord,
  unmatched,
  unmatchedKey,
  valueText,
  type DepartedPerson,
  type DirectoryDifference,
  type UnmatchedCandidate,
  type UnmatchedRecord,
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
  const [confirming, setConfirming] = useState(false)
  const release = useMutation({
    mutationFn: () => releaseEdit(row.email, row.field),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      setConfirming(false)
      toast.success(
        `Released the admin edit of ${fieldLabel(row.field).toLowerCase()} for ${row.email}. The sources speak for it again.`,
      )
      void queryClient.invalidateQueries({ queryKey: differencesKey })
      void queryClient.invalidateQueries({ queryKey: sourcesKey })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (error) => {
      setConfirming(false)
      toast.error(directoryFailure(error))
    },
  })
  return (
    <>
      <Button type="button" size="small" variant="secondary" onClick={() => setConfirming(true)}>
        Release
      </Button>
      <ConfirmAction
        open={confirming}
        title={`Release the admin edit of ${fieldLabel(row.field).toLowerCase()}?`}
        body={`${row.email} goes back to ${
          row.source ? `what ${row.source} says` : 'what the sources say'
        }: ${valueText(row.source_value)}. The admin edit, ${valueText(row.admin_value)}, is removed and cannot be restored here.`}
        confirmLabel="Release"
        busyLabel="Releasing…"
        busy={release.isPending}
        onCancel={() => setConfirming(false)}
        onConfirm={() => release.mutate()}
      />
    </>
  )
}

const DIFFERENCE_COLUMNS: Column<DirectoryDifference>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row, shown) => (
      <span className="tw:flex tw:min-w-0 tw:flex-col">
        <AppLink href={personHref(row.email)}>{row.email}</AppLink>
        {!shown.has('admin') && (
          <span className="tw:text-xs tw:text-muted-foreground">
            {`${fieldLabel(row.field)}: ${valueText(row.admin_value)}. ${
              row.source ? `${row.source} says` : 'The sources say'
            } ${valueText(row.source_value)}.`}
          </span>
        )}
      </span>
    ),
  },
  {
    id: 'field',
    header: 'Field',
    cell: (row) => fieldLabel(row.field),
    col: { width: '140px' },
    compact: 'hide',
  },
  {
    id: 'admin',
    header: 'Admin edit',
    cell: (row) => valueText(row.admin_value),
    col: { width: '240px' },
    compact: 'hide',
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

export function DifferencesSection({
  api,
  peopleOn = true,
}: {
  api: ApiClient
  peopleOn?: boolean
}) {
  const { term, setTerm } = useUrlSearchTerm('differences')
  const [opened, setOpened] = useState<DirectoryDifference | null>(null)
  const query = useQuery({ queryKey: differencesKey, queryFn: differences })
  return (
    <>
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
          ...(peopleOn
            ? {
                rowActions: {
                  label: (row: DirectoryDifference) => `Actions for ${row.email}`,
                  menu: (row: DirectoryDifference) => [
                    { label: 'Aliases and account', onSelect: () => setOpened(row) },
                  ],
                },
              }
            : {}),
          messages: {
            loading: 'Loading differences…',
            empty: '',
            failed: 'The differences did not load. Reload the page to try again.',
          },
        }}
      />
      {opened && <PersonDialog api={api} person={opened.email} onClose={() => setOpened(null)} />}
    </>
  )
}

function NothingToReview({ text }: { text: string }) {
  return <p className="tw:m-0 tw:py-4 tw:text-sm">{text}</p>
}

const REASON_WORDS: Record<UnmatchedRecord['reason'], string> = {
  duplicate_email:
    'Another person already holds this email under a different id from the same provider.',
  ambiguous: 'More than one person could be this record.',
  email_taken: 'Its new email belongs to someone else.',
  no_email: 'The record has no email, so nobody could be picked for it.',
  duplicate_employee_id: 'Another record of this source has the same employee number.',
}

function LinkActions({ row }: { row: UnmatchedRecord }) {
  const queryClient = useQueryClient()
  const [choosing, setChoosing] = useState(false)
  const link = useMutation({
    mutationFn: (candidate: UnmatchedCandidate) => linkRecord(candidate.person_id, row.id),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (person) => {
      toast.success(`Linked ${row.email} to ${person.email}.`, {
        action: {
          label: 'Undo',
          onClick: () => {
            unlinkRecord(person.person_id, row.id)
              .then(() => {
                void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
                void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
              })
              .catch((error: unknown) => toast.error(identityFailure(error)))
          },
        },
      })
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (error) => {
      toast.error(identityFailure(error))
      if (identitySettled(error)) void queryClient.invalidateQueries({ queryKey: unmatchedKey })
    },
  })
  return (
    <div className="tw:flex tw:flex-wrap tw:gap-2">
      {row.candidates.map((candidate) => (
        <Button
          key={candidate.person_id}
          type="button"
          size="small"
          variant="secondary"
          disabled={link.isPending}
          onClick={() => link.mutate(candidate)}
        >
          {`Link to ${candidate.email}`}
        </Button>
      ))}
      <Button
        type="button"
        size="small"
        variant="invisible"
        disabled={link.isPending}
        onClick={() => setChoosing(true)}
      >
        {row.candidates.length > 0 ? 'Someone else…' : 'Link to a person…'}
      </Button>
      {choosing && <LinkRecordDialog record={row} onClose={() => setChoosing(false)} />}
    </div>
  )
}

const UNMATCHED_COLUMNS: Column<UnmatchedRecord>[] = [
  {
    id: 'person',
    header: 'Record',
    cell: (row, shown) => {
      const title = row.name || row.email || row.external_id
      const facts = [row.email, `from ${row.source}`, row.title]
      if (shown.has('reason'))
        return <ResourceName title={title} meta={facts.filter(Boolean).join(' · ')} />
      return (
        <>
          <StackedName title={title}>
            {[...facts, REASON_WORDS[row.reason]].filter(Boolean).join(' · ')}
          </StackedName>
          {!shown.has('link') && <LinkActions row={row} />}
        </>
      )
    },
  },
  {
    id: 'reason',
    header: 'Why',
    cell: (row) => REASON_WORDS[row.reason],
    col: { width: '280px' },
    compact: 'hide',
  },
  {
    id: 'link',
    header: 'Link',
    cell: (row) => <LinkActions row={row} />,
    col: { width: '360px' },
    compact: 'hide',
  },
]

export function UnmatchedSection({ shown = true }: { shown?: boolean }) {
  const { term, setTerm } = useUrlSearchTerm('unmatched')
  const found = useQuery({
    queryKey: unmatchedKey,
    queryFn: unmatched,
    retry: false,
    enabled: shown,
  })
  if (!shown) return null
  if (found.isSuccess && found.data === null) return null
  const query = { ...found, data: found.data ?? undefined }
  return (
    <IndexSection
      anchorId="unmatched"
      title="Unmatched"
      meta="Records from your identity providers and SCIM pushes that could not be tied to exactly one person. Link one yourself; nothing is merged for you."
      query={query}
      toolbarLabel="Search unmatched records"
      search={{
        label: 'Search unmatched records',
        placeholder: 'Search by name or email…',
        value: term,
        onChange: setTerm,
        searchText: (row) => [row.email, row.name ?? '', row.source],
      }}
      count={{ noun: 'record' }}
      empty={<NothingToReview text="Every record is matched." />}
      nothingFound="No unmatched record matches this search."
      body={{
        columns: UNMATCHED_COLUMNS,
        rowKey: (row) => row.id,
        messages: {
          loading: 'Loading unmatched records…',
          empty: '',
          failed: 'The unmatched records did not load. Reload the page to try again.',
        },
      }}
    />
  )
}

function departedColumns(): Column<DepartedPerson>[] {
  return [
    {
      id: 'person',
      header: 'Person',
      cell: (row, shown) => {
        const facts = [row.email, ...row.providers.map((p) => `${p.source}: ${p.account_status}`)]
        if (shown.has('grace'))
          return <ResourceName title={row.name || row.email} meta={facts.join(' · ')} />
        return (
          <StackedName title={row.name || row.email}>
            {facts.join(' · ')}
            {' · '}
            {row.past_grace ? 'Already out of the chart' : 'Leaves the chart '}
            {!row.past_grace && <Timestamp value={row.grace_ends_at} />}
          </StackedName>
        )
      },
    },
    {
      id: 'left',
      header: 'Reported as left',
      cell: (row) => <Timestamp value={row.departed_at} />,
      col: { width: '200px' },
      compact: 'hide',
    },
    {
      id: 'grace',
      header: 'Leaves the chart',
      cell: (row) => (row.past_grace ? 'Already out' : <Timestamp value={row.grace_ends_at} />),
      col: { width: '200px' },
      compact: 'hide',
    },
  ]
}

export function DepartedSection({ api, shown = true }: { api: ApiClient; shown?: boolean }) {
  const { term, setTerm } = useUrlSearchTerm('departed')
  const [opened, setOpened] = useState<DepartedPerson | null>(null)
  const found = useQuery({ queryKey: departedKey, queryFn: departed, retry: false, enabled: shown })
  const failure = found.error
  if (!shown) return null
  if (failure instanceof ApiError && [404, 405, 409, 501].includes(failure.status)) return null
  return (
    <>
      <IndexSection
        anchorId="departed"
        title="Left"
        meta="People an identity provider reports as having left. They stay in the chart, counts and search until their grace period ends; their records are kept."
        query={found}
        toolbarLabel="Search people who left"
        search={{
          label: 'Search people who left',
          placeholder: 'Search by name or email…',
          value: term,
          onChange: setTerm,
          searchText: (row) => [row.email, row.name ?? ''],
        }}
        count={{ noun: 'person', plural: 'people' }}
        empty={<NothingToReview text="No identity provider reports anyone as having left." />}
        nothingFound="Nobody who left matches this search."
        body={{
          columns: departedColumns(),
          rowKey: (row) => row.person_id,
          rowActions: {
            label: (row: DepartedPerson) => `Actions for ${row.email}`,
            menu: (row: DepartedPerson) => [
              { label: 'Aliases and account', onSelect: () => setOpened(row) },
            ],
          },
          messages: {
            loading: 'Loading people who left…',
            empty: '',
            failed: 'The people who left did not load. Reload the page to try again.',
          },
        }}
      />
      {opened && (
        <PersonDialog
          api={api}
          person={opened.email}
          userId={opened.user_id}
          onClose={() => setOpened(null)}
        />
      )}
    </>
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

export function PersonLookupSection({ api }: { api: ApiClient }) {
  const pickerId = useId()
  const [opened, setOpened] = useUrlParam('person')
  const [picked, setPicked] = useState<PersonOption | null>(null)
  return (
    <>
      <SectionCard
        id="person-lookup"
        title="Look up a person"
        description="Open any person to add an alias or link an Agnes account, whether or not they are in a list here."
      >
        <DirectoryPersonPicker
          id={pickerId}
          label="Find a person"
          value={picked}
          onChange={(person) => {
            setPicked(person)
            if (person) setOpened(person.email)
          }}
        />
      </SectionCard>
      {opened && (
        <PersonDialog
          api={api}
          person={opened}
          onClose={() => {
            setOpened(null)
            setPicked(null)
          }}
        />
      )}
    </>
  )
}
