import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { ApiClient } from '../../api/client'
import { AppLink, Note, builderErrorText, type BuilderShellContent } from '../../patterns'
import { storeUploadApi, type PackagePreview } from './api'
import {
  blockedEntity,
  humanizeName,
  lintFindings,
  reviewRejection,
  uploadError,
  type EntityType,
} from './model'
import { Preview } from './Preview'
import {
  DetailsSection,
  ListingSection,
  PackageSection,
  type Details,
  type LintState,
  type Listing,
  type ReadState,
} from './Sections'

const FLASH_KEY = 'agnes.flash.toast'
const RECHECK_MS = 600
const EMPTY_DETAILS: Details = { title: '', name: '', tagline: '', description: '' }
const EMPTY_LISTING: Listing = {
  category: '',
  publisherKind: 'organization',
  videoUrl: '',
  photo: null,
  docs: [],
}

type Check = { name: string; category: string; description: string }

function sameCheck(a: Check, b: Check) {
  return a.name === b.name && a.category === b.category && a.description === b.description
}

function listingEdited(listing: Listing) {
  return (
    listing.category !== EMPTY_LISTING.category ||
    listing.publisherKind !== EMPTY_LISTING.publisherKind ||
    listing.videoUrl.trim() !== '' ||
    listing.photo !== null ||
    listing.docs.length > 0
  )
}

function blockedReason(
  type: EntityType | null,
  file: File | null,
  read: ReadState,
  details: Details,
) {
  if (!type) return 'Choose what you are uploading.'
  if (!file) return 'Drop a ZIP archive.'
  if (read.kind === 'reading') return 'The package is still being read.'
  if (read.kind !== 'read') return 'The package has not been read.'
  if (!details.title.trim()) return 'Give it a title.'
  if (!details.name.trim()) return 'Give it a name.'
  return null
}

export function useStoreUpload(api: ApiClient, isAdmin: boolean, initialType?: EntityType) {
  const client = useMemo(() => storeUploadApi(api), [api])
  const guardrails = useQuery({
    queryKey: ['store-guardrails'],
    queryFn: () => client.guardrails(),
  })
  const categories = useQuery({
    queryKey: ['store-categories'],
    queryFn: () => client.categories(),
  })

  const [type, setType] = useState<EntityType | null>(initialType ?? null)
  const [file, setFile] = useState<File | null>(null)
  const [pkg, setPkg] = useState<PackagePreview | null>(null)
  const [read, setRead] = useState<ReadState>({ kind: 'idle' })
  const [lint, setLint] = useState<LintState>({ kind: 'idle' })
  const [details, setDetails] = useState<Details>(EMPTY_DETAILS)
  const [listing, setListing] = useState<Listing>(EMPTY_LISTING)
  const [submitting, setSubmitting] = useState<'reviewing' | 'uploading' | null>(null)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [left, setLeft] = useState(false)
  const gen = useRef(0)
  const checked = useRef<Check>({ name: '', category: '', description: '' })
  const latest = useRef<Check>(checked.current)
  const titleEdited = useRef(false)
  const touched = useRef({ name: false, description: false })

  const owner = guardrails.data?.owner_username ?? ''

  async function readPackage(nextFile: File, nextType: EntityType) {
    const my = ++gen.current
    setPkg(null)
    setRead({ kind: 'reading' })
    setLint({ kind: 'idle' })
    let result: PackagePreview
    try {
      result = await client.preview(nextFile, nextType)
    } catch (error) {
      if (my === gen.current) setRead({ kind: 'error', message: uploadError(error) })
      return
    }
    if (my !== gen.current) return
    const name = result.name ?? ''
    const description = result.description ?? ''
    checked.current = { name, category: '', description }
    setPkg(result)
    setRead({ kind: 'read' })
    setDetails((previous) => {
      const next = {
        ...previous,
        name: touched.current.name ? previous.name : name,
        description: touched.current.description ? previous.description : description,
      }
      if (titleEdited.current) return next
      return {
        ...next,
        title:
          (!touched.current.name && result.title) ||
          humanizeName(next.name.trim(), guardrails.data?.title_acronyms ?? {}),
      }
    })
    if (nextType !== 'skill') return
    setLint({ kind: 'running' })
    try {
      const run = await client.lint(nextFile, nextType, description)
      if (my === gen.current) setLint({ kind: 'done', findings: lintFindings(run) ?? [] })
    } catch (error) {
      if (my === gen.current) setLint({ kind: 'error', message: builderErrorText(error) })
    }
  }

  function chooseType(next: EntityType) {
    setType(next)
    if (file) void readPackage(file, next)
  }

  function chooseFile(next: File | null) {
    gen.current += 1
    touched.current = { name: false, description: false }
    setFile(next)
    setPkg(null)
    setRead({ kind: 'idle' })
    setLint({ kind: 'idle' })
    if (next && type) void readPackage(next, type)
  }

  function editDetails(patch: Partial<Details>) {
    if (patch.title !== undefined) titleEdited.current = patch.title.trim() !== ''
    if (patch.name !== undefined) touched.current.name = true
    if (patch.description !== undefined) touched.current.description = true
    const edited = titleEdited.current
    setDetails((previous) => {
      const next = { ...previous, ...patch }
      if (edited || patch.name === undefined) return next
      return {
        ...next,
        title: humanizeName(next.name.trim(), guardrails.data?.title_acronyms ?? {}),
      }
    })
  }

  async function recheck(nextFile: File, nextType: EntityType, current: Check) {
    const my = ++gen.current
    const previous = checked.current
    checked.current = current
    try {
      const result = await client.preview(nextFile, nextType, {
        name: current.name,
        category: current.category,
      })
      if (my === gen.current) setPkg(result)
    } catch (error) {
      if (my !== gen.current) return
      if (sameCheck(latest.current, current)) {
        setRead({ kind: 'error', message: uploadError(error) })
      } else if (checked.current === current) {
        checked.current = previous
      }
      return
    }
    if (nextType !== 'skill' || my !== gen.current) return
    setLint({ kind: 'running' })
    try {
      const run = await client.lint(nextFile, nextType, current.description)
      if (my === gen.current) setLint({ kind: 'done', findings: lintFindings(run) ?? [] })
    } catch (error) {
      if (my === gen.current) setLint({ kind: 'error', message: builderErrorText(error) })
    }
  }

  const current: Check = {
    name: details.name.trim(),
    category: listing.category,
    description: details.description,
  }
  useEffect(() => {
    latest.current = current
  })
  const stale = read.kind === 'read' && !sameCheck(current, checked.current)
  useEffect(() => {
    if (!stale || !file || !type) return
    const timer = setTimeout(() => void recheck(file, type, current), RECHECK_MS)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reruns on the checked values only
  }, [stale, file, type, current.name, current.category, current.description])

  async function aiRejection(upload: File, uploadType: EntityType) {
    try {
      return reviewRejection(await client.review(upload, uploadType, details.description))
    } catch (error) {
      console.warn('AI pre-review failed; uploading for the admin queue instead', error)
      return null
    }
  }

  async function submit() {
    if (!file || !type) return
    setSubmitError(null)
    if (guardrails.data?.llm_review_ready) {
      setSubmitting('reviewing')
      const rejection = await aiRejection(file, type)
      if (rejection) {
        setSubmitError(rejection)
        setSubmitting(null)
        return
      }
    }
    setSubmitting('uploading')
    let entityId: string
    try {
      const entity = await client.create({
        file,
        type,
        name: details.name.trim(),
        title: details.title.trim(),
        description: details.description,
        tagline: details.tagline.trim(),
        category: listing.category,
        videoUrl: listing.videoUrl.trim(),
        photo: listing.photo,
        docs: listing.docs,
        publisherKind: isAdmin ? listing.publisherKind : undefined,
      })
      entityId = entity.id
    } catch (error) {
      const blocked = blockedEntity(error)
      if (blocked) {
        flushSync(() => setLeft(true))
        window.location.assign(`/marketplace/flea/${encodeURIComponent(blocked)}`)
        return
      }
      setSubmitError(uploadError(error))
      setSubmitting(null)
      return
    }
    try {
      sessionStorage.setItem(
        FLASH_KEY,
        JSON.stringify({ kind: 'info', msg: 'Uploaded — review in progress.' }),
      )
    } catch (error) {
      console.warn('Could not queue the upload toast', error)
    }
    flushSync(() => setLeft(true))
    window.location.assign(`/marketplace/flea/${encodeURIComponent(entityId)}`)
  }

  const busy = submitting !== null
  const reason = blockedReason(type, file, read, details)

  const config = (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <PackageSection
        type={type}
        onType={chooseType}
        file={file}
        onFile={chooseFile}
        read={read}
        onRead={() => file && type && void readPackage(file, type)}
        lint={lint}
        guardrails={guardrails.data}
        disabled={busy}
      />
      <DetailsSection
        details={details}
        onChange={editDetails}
        owner={owner}
        minDescription={guardrails.data?.min_description_chars}
        disabled={busy}
      />
      <ListingSection
        listing={listing}
        onChange={(patch) => setListing((previous) => ({ ...previous, ...patch }))}
        categories={categories.data}
        isAdmin={isAdmin}
        disabled={busy}
      />
      {submitError && (
        <Note tone="warn" heading="Not uploaded.">
          <span className="tw:whitespace-pre-line">{submitError}</span>{' '}
          <AppLink href="/store/examples">See examples</AppLink>
        </Note>
      )}
    </div>
  )

  const shell: BuilderShellContent = {
    config,
    dirty:
      !left &&
      (file !== null ||
        type !== (initialType ?? null) ||
        listingEdited(listing) ||
        Object.values(details).some((value) => value.trim() !== '')),
    configLabel: 'Submission',
    configHint: 'the package, how it is named, and where it is listed',
    preview: {
      label: 'In the marketplace',
      hint: 'what people browsing the flea market will see',
      children: <Preview type={type} pkg={pkg} details={details} listing={listing} owner={owner} />,
    },
  }

  const primaryAction = (
    <span className="tw:flex tw:items-center tw:gap-2">
      {reason && <span className="tw:text-xs tw:text-muted-foreground">{reason}</span>}
      <Button
        variant="primary"
        disabled={busy}
        disabledReason={reason ?? undefined}
        onClick={() => void submit()}
      >
        {submitting === 'reviewing'
          ? 'Reviewing with AI…'
          : submitting === 'uploading'
            ? 'Uploading…'
            : 'Upload'}
      </Button>
    </span>
  )

  return { shell, primaryAction }
}
