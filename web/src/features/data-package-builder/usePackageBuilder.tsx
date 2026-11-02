import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, errorDetail, rawDetail } from '../../api/errors'
import {
  ConfirmAction,
  Note,
  StateView,
  useBuilderConversation,
  type BuilderShellContent,
  type BuilderTurnRequest,
} from '../../patterns'
import { SaveButton } from '../semantic-model-builder/SaveButton'
import { dataPackageBuilderApi, type Grant, type StoredPackage } from './api'
import {
  EMPTY_DRAFT,
  MAX_QUESTIONS,
  MAX_QUESTION_LENGTH,
  questionList,
  applyPatch,
  sameDraft,
  toTurnDraft,
  type PackageDraft,
  type PackagePatch,
  type Requirement,
} from './draft'
import { PackageForm } from './PackageForm'
import { createFailureText, createPackage, updateFailureText, updatePackage } from './save'
import {
  discardParkedPackage,
  parkPackageDraft,
  readParkedPackage,
  resumeParkedPackage,
  returnNote,
} from './storedDraft'

const EVERYONE_SCOPE = 'everyone'

const STARTERS = [
  'Our sales pipeline tables',
  'Everything finance needs for invoicing',
  'Which tables are not in a package yet?',
]

const INTRO_NEW =
  'Tell me what this package should carry and who it is for. I will propose the tables and the groups — you review the access before anything is written.'

const INTRO_EDIT =
  'This package already exists. Tell me what should change — tables to add, who should get it — and I will update the draft. Remove a table or a group in the configuration. Nothing is written until you save.'

interface Message {
  tone: 'warn' | 'neutral'
  text: string
  link?: { label: string; href: string }
}

function storedDraft(pkg: StoredPackage, grants: Grant[]): PackageDraft {
  return {
    name: pkg.name,
    slug: pkg.slug,
    slugTouched: true,
    description: pkg.description ?? '',
    status: pkg.status ?? 'prod',
    category: pkg.category ?? '',
    questions: (pkg.example_questions ?? []).join('\n'),
    tables: (pkg.tables ?? []).map((table) => table.id),
    groups: Object.fromEntries(
      grants.map((grant) => [grant.group_id, (grant.requirement ?? 'available') as Requirement]),
    ),
  }
}

function saveError(error: unknown, creating: boolean): string {
  const detail = rawDetail(error)
  if (
    error instanceof ApiError &&
    error.status === 409 &&
    JSON.stringify(detail ?? '').includes('slug_exists')
  )
    return 'That URL slug is already used by another package. Change the slug and save again.'
  return `Could not ${creating ? 'create' : 'save'} the package: ${errorDetail(error)}`
}

export function usePackageBuilder(
  api: ApiClient,
  packageId?: string,
): {
  shell: BuilderShellContent
  primaryAction?: ReactNode
  packageName?: string
} {
  const client = useMemo(() => dataPackageBuilderApi(api), [api])
  const editing = packageId !== undefined
  const tables = useQuery({ queryKey: ['package-builder', 'tables'], queryFn: client.tables })
  const groups = useQuery({ queryKey: ['package-builder', 'groups'], queryFn: client.groups })
  const stored = useQuery({
    queryKey: ['package-builder', 'package', packageId],
    queryFn: async () => {
      const id = packageId ?? ''
      const [pkg, grants] = await Promise.all([client.get(id), client.grants(id)])
      return { pkg, grants }
    },
    enabled: editing,
    staleTime: Infinity,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })

  const [parked] = useState(() => (editing ? null : readParkedPackage()))
  const resumed = useRef(false)
  const [leaving, setLeaving] = useState<string | null>(null)
  const [draft, setDraft] = useState<PackageDraft>(EMPTY_DRAFT)
  const [saved, setSaved] = useState<PackageDraft>(EMPTY_DRAFT)
  const [saving, setSaving] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [message, setMessage] = useState<Message | null>(null)
  const sent = useRef<PackageDraft>(EMPTY_DRAFT)
  const reload = useRef<{ submitted: PackageDraft; keep: boolean } | null>(null)
  const groupGrants = useMemo(
    () => (stored.data?.grants ?? []).filter((grant) => grant.scope !== EVERYONE_SCOPE),
    [stored.data],
  )
  const carriers = useMemo(
    () =>
      (stored.data?.grants ?? [])
        .filter((grant) => grant.scope === EVERYONE_SCOPE)
        .map((grant) => grant.group_id),
    [stored.data],
  )
  const everyone = carriers.length > 0
  const groupChoices = useMemo(
    () => (groups.data ?? []).filter((group) => !carriers.includes(group.id)),
    [groups.data, carriers],
  )

  useEffect(() => {
    if (!stored.data) return
    const next = storedDraft(stored.data.pkg, groupGrants)
    const pending = reload.current
    reload.current = null
    setSaved(next)
    setDraft((current) =>
      pending && (pending.keep || !sameDraft(current, pending.submitted)) ? current : next,
    )
  }, [stored.data, groupGrants])

  const send = useCallback(
    (request: BuilderTurnRequest<PackageDraft>, signal: AbortSignal) => {
      sent.current = request.draft
      return client.turn({ ...request, draft: toTurnDraft(request.draft) }, signal)
    },
    [client],
  )
  const onPatch = useCallback(
    (patch: PackagePatch) => setDraft((current) => applyPatch(current, patch, sent.current)),
    [],
  )
  const conversation = useBuilderConversation<PackageDraft, PackagePatch>({
    draft,
    send,
    onPatch,
    suggestions: editing || parked ? [] : STARTERS,
    initialMessages: parked?.messages,
  })

  useEffect(() => {
    if (!parked || resumed.current || !tables.data) return
    resumed.current = true
    const back = resumeParkedPackage(
      parked,
      tables.data.map((table) => table.id),
    )
    discardParkedPackage()
    setDraft(back.draft)
    setMessage({ tone: 'neutral', text: returnNote(back.added) })
  }, [parked, tables.data])

  useEffect(() => {
    if (leaving) window.location.assign(leaving)
  }, [leaving])

  const leaveFor = (href: string) => {
    parkPackageDraft({
      draft,
      knownTables: (tables.data ?? []).map((table) => table.id),
      messages: conversation.messages,
    })
    setLeaving(href)
  }

  const write = () => {
    const submitted = draft
    setConfirming(false)
    setSaving(true)
    setMessage(null)
    if (!editing) {
      createPackage(client, submitted)
        .then((outcome) => {
          const failure = createFailureText(outcome)
          const href = `/admin/data-packages/${encodeURIComponent(outcome.id)}`
          setSaved(submitted)
          discardParkedPackage()
          if (failure)
            setMessage({ tone: 'warn', text: failure, link: { label: 'Open the package', href } })
          else window.location.assign(href)
        })
        .catch((error: unknown) => setMessage({ tone: 'warn', text: saveError(error, true) }))
        .finally(() => setSaving(false))
      return
    }
    updatePackage(client, packageId, submitted, saved, groupGrants)
      .then(async (failed) => {
        setMessage({
          tone: failed ? 'warn' : 'neutral',
          text: updateFailureText(failed) ?? 'Changes saved.',
        })
        reload.current = { submitted, keep: failed > 0 }
        await stored.refetch()
      })
      .catch((error: unknown) => setMessage({ tone: 'warn', text: saveError(error, false) }))
      .finally(() => setSaving(false))
  }

  const save = () => {
    if (!draft.name.trim()) {
      setMessage({ tone: 'warn', text: 'A name is required — the slug derives from it.' })
      return
    }
    if (!draft.slug.trim()) {
      setMessage({
        tone: 'warn',
        text: 'The URL slug is empty — the name has no letters or digits it can use. Type a slug.',
      })
      return
    }
    const questions = questionList(draft.questions)
    const questionCount = questions.length
    const tooLong = questions.find((question) => Array.from(question).length > MAX_QUESTION_LENGTH)
    if (tooLong) {
      setMessage({
        tone: 'warn',
        text: `An example question is longer than ${MAX_QUESTION_LENGTH} characters: “${tooLong.slice(0, 60)}…”. Shorten it and save again.`,
      })
      return
    }
    if (questionCount > MAX_QUESTIONS) {
      setMessage({
        tone: 'warn',
        text: `${questionCount} example questions — a package takes up to ${MAX_QUESTIONS}. Remove ${questionCount - MAX_QUESTIONS} and save again.`,
      })
      return
    }
    if (!editing && Object.keys(draft.groups).length === 0) {
      setConfirming(true)
      return
    }
    write()
  }

  const failed = tables.isError || groups.isError || stored.isError
  const pending = tables.isPending || groups.isPending || (editing && stored.isPending)
  const ready = !failed && !pending

  const config = pending ? (
    <StateView
      state="loading"
      message={editing ? 'Loading the package' : 'Loading tables and groups'}
    />
  ) : failed ? (
    <Note
      tone="warn"
      heading={editing ? 'Could not load the package' : 'Could not load tables and groups'}
      action={{
        label: 'Try again',
        onClick: () => {
          void tables.refetch()
          void groups.refetch()
          if (editing) void stored.refetch()
        },
      }}
    >
      Nothing can be saved until they load.
    </Note>
  ) : (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {message && (
        <Note tone={message.tone} action={message.link}>
          {message.text}
        </Note>
      )}
      {everyone && (
        <Note tone="neutral">
          This package is also shared with everyone in the workspace. Change that on the
          package&apos;s page — the groups below do not include it.
        </Note>
      )}
      <PackageForm
        draft={draft}
        onChange={setDraft}
        tables={tables.data}
        groups={groupChoices}
        editing={editing}
        pending={saving}
        onLeave={editing ? undefined : leaveFor}
      />
      <ConfirmAction
        open={confirming}
        title="Not shared with anyone yet"
        body="No group gets this package, so only admins will see it. You can share it later on the package's page."
        confirmLabel="Create without sharing"
        busy={saving}
        tone="primary"
        onCancel={() => setConfirming(false)}
        onConfirm={write}
      />
    </div>
  )

  return {
    shell: {
      conversation,
      intro: editing ? INTRO_EDIT : INTRO_NEW,
      placeholder: editing ? 'Tell me what should change…' : 'Describe the package you need…',
      config,
      configLabel: 'Configuration',
      configHint: 'what the package carries and who gets it, editable by hand',
      dirty: ready && leaving === null && !sameDraft(draft, saved),
    },
    packageName: stored.data?.pkg.name,
    primaryAction: ready ? (
      <SaveButton
        verb={editing ? 'Save changes' : 'Create package'}
        saving={saving}
        disabledReason={draft.name.trim() ? undefined : 'Enter a package name.'}
        onSave={save}
      />
    ) : undefined,
  }
}
