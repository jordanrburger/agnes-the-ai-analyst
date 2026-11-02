import { Button, ButtonInline } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useRef, useState } from 'react'
import { Note, Segmented, StateView } from '../../patterns'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { DialogShell } from '../../patterns/DialogShell'
import { errorBody, errorCode, readableError, type EditorApi, type WorkingCopySaved } from './api'
import {
  blockRows,
  changesOf,
  codeHunks,
  compile,
  normalizeText,
  segments,
  splitBlocks,
  tooLargeToCompare,
} from './compare'
import { CodeDiff, PartsPicker, VisualDiff } from './ComparePanes'
import { prepare } from './document'
import { downloadMarkdown } from './download'

export type RebaseReason = 'publish' | 'open'

export interface RebaseOutcome {
  saved: WorkingCopySaved
  markdown: string | null
  title: string | null
  continuePublishing: boolean
}

interface Newest {
  version: number
  text: string | null
  title: string | null
}

type View = 'visual' | 'code' | 'parts'

export function RebaseDialog({
  api,
  copyId,
  artifactId,
  reason,
  baseDeleted,
  mine: mineDraft,
  getRevision,
  onResolved,
  onStale,
  onClose,
}: {
  api: EditorApi
  copyId: string
  artifactId: string
  reason: RebaseReason
  baseDeleted: boolean
  mine: { markdown: string; title: string }
  getRevision: () => number
  onResolved: (outcome: RebaseOutcome) => void
  onStale: () => void
  onClose: () => void
}) {
  const mine = useMemo(() => normalizeText(mineDraft.markdown), [mineDraft.markdown])
  const [round, setRound] = useState(0)
  const [view, setView] = useState<View>('visual')
  const [taken, setTaken] = useState<ReadonlySet<number>>(new Set())
  const [confirmSwitch, setConfirmSwitch] = useState(false)

  const newest = useQuery({
    queryKey: ['artifact-editor', 'newest', artifactId, round],
    queryFn: async (): Promise<Newest> => {
      const list = await api.versions(artifactId)
      const live = list.data.filter((row) => row.state === 'live')
      const top = live.reduce<(typeof live)[number] | null>(
        (best, row) => (best === null || row.number > best.number ? row : best),
        null,
      )
      if (!top) throw new Error('This artifact has no published version.')
      if (top.source_type !== 'markdown') return { version: top.number, text: null, title: null }
      const fetched = await api.versionText(artifactId, top.number)
      if (fetched.representation !== 'source_markdown') {
        return { version: top.number, text: null, title: null }
      }
      return {
        version: top.number,
        text: normalizeText(fetched.text),
        title: fetched.title,
      }
    },
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  })

  const analysis = useMemo(() => {
    const data = newest.data
    if (!data || data.text === null) return null
    const refusal = prepare(data.text).refusal ?? prepare(mine).refusal
    if (tooLargeToCompare(mine, data.text)) return { refusal, large: true as const }
    const list = segments(mine, data.text)
    const hunks = codeHunks(mine, data.text)
    if (!list || !hunks) return { refusal, large: true as const }
    const rows = refusal
      ? null
      : blockRows(splitBlocks(prepare(mine).body), splitBlocks(prepare(data.text).body))
    return { refusal, large: false as const, list, hunks, rows, changes: changesOf(list) }
  }, [newest.data, mine])

  const onResolvedRef = useRef(onResolved)
  onResolvedRef.current = onResolved

  const rebase = useMutation({
    mutationFn: (choice: {
      body: { markdown?: string; title?: string }
      continuePublishing: boolean
    }) => {
      if (!newest.data) throw new Error('The newest version is not loaded.')
      return api.rebase(copyId, {
        to_version: newest.data.version,
        expected_revision: getRevision(),
        ...choice.body,
      })
    },
    onSuccess: (saved, choice) =>
      onResolvedRef.current({
        saved,
        markdown: choice.body.markdown ?? null,
        title: choice.body.title ?? null,
        continuePublishing: choice.continuePublishing,
      }),
    onError: () => setConfirmSwitch(false),
    meta: { errorShownInline: true },
  })

  const finish = (choice: { markdown?: string; title?: string }, continuePublishing: boolean) =>
    rebase.mutate({ body: choice, continuePublishing })

  const dismiss = () => {
    if (!rebase.isPending) onClose()
  }

  const compiled = analysis && !analysis.large ? compile(analysis.list, taken) : null
  const compiledRefusal = compiled === null ? null : prepare(compiled).refusal
  const code = rebase.isError ? errorCode(rebase.error) : ''
  const body = rebase.isError ? errorBody(rebase.error) : {}
  const moved = code === 'base_not_head'
  const stale = code === 'stale_revision'
  const busy = code === 'publish_in_progress'
  const canTake = analysis !== null && !analysis.refusal && !analysis.large
  const version = newest.data?.version

  const heading = baseDeleted
    ? 'The version you started from was deleted'
    : 'A newer version exists'
  const lead = baseDeleted
    ? `Your working copy was taken from a version that no longer exists. Version ${version ?? '…'} is the newest. Your text is kept as it is until you choose.`
    : reason === 'publish'
      ? `Version ${version ?? '…'} was published while you were editing, so yours cannot go on top of it yet. Your text is kept as it is until you choose.`
      : `Version ${version ?? '…'} was published after you started this working copy. Your text is kept as it is until you choose.`

  if (view === 'parts' && analysis && !analysis.large) {
    return (
      <DialogShell
        open
        size="large"
        title="Take parts of the newest version"
        body="For each change, pick the text to use. The result replaces your working copy text, and you can keep editing it before you publish."
        onDismiss={dismiss}
        error={
          rebase.isError && !moved && !stale && !busy
            ? readableError(rebase.error, 'Could not apply')
            : undefined
        }
        actions={
          <>
            <Button
              type="button"
              variant="invisible"
              disabled={rebase.isPending}
              onClick={() => setView('visual')}
            >
              Back
            </Button>
            <Button
              type="button"
              variant="primary"
              disabled={rebase.isPending}
              disabledReason={compiledRefusal ?? undefined}
              onClick={() => compiled !== null && finish({ markdown: compiled }, false)}
            >
              {rebase.isPending ? 'Applying…' : 'Use this text'}
            </Button>
          </>
        }
      >
        {compiledRefusal && <Note tone="warn">{compiledRefusal}</Note>}
        {(moved || stale || busy) && (
          <Moved
            kind={busy ? 'busy' : stale ? 'stale' : 'moved'}
            head={body.head_version}
            onReload={() => (stale ? onStale() : reload())}
          />
        )}
        <PartsPicker
          changes={analysis.changes}
          taken={taken}
          onToggle={(id, takeNew) =>
            setTaken((current) => {
              const next = new Set(current)
              if (takeNew) next.add(id)
              else next.delete(id)
              return next
            })
          }
          onAll={(takeNew) =>
            setTaken(takeNew ? new Set(analysis.changes.map((change) => change.id)) : new Set())
          }
        />
      </DialogShell>
    )
  }

  function reload() {
    rebase.reset()
    setTaken(new Set())
    setView('visual')
    setRound((n) => n + 1)
  }

  return (
    <>
      <DialogShell
        open
        size="large"
        title={heading}
        body={lead}
        onDismiss={dismiss}
        error={
          rebase.isError && !moved && !stale && !busy
            ? readableError(rebase.error, 'Could not apply')
            : undefined
        }
        actions={
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: 8,
              justifyContent: 'flex-end',
              width: '100%',
            }}
          >
            <Button type="button" variant="invisible" disabled={rebase.isPending} onClick={onClose}>
              Decide later
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={rebase.isPending}
              disabledReason={
                canTake ? undefined : 'The new version cannot be compared with yours.'
              }
              onClick={() => setConfirmSwitch(true)}
            >
              Switch to the new version
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={rebase.isPending}
              disabledReason={
                !canTake
                  ? 'The new version cannot be compared with yours.'
                  : analysis.changes.length === 0
                    ? 'The new version changes nothing you could take.'
                    : undefined
              }
              onClick={() => setView('parts')}
            >
              Take parts of it
            </Button>
            <Button
              type="button"
              variant="primary"
              disabled={rebase.isPending}
              disabledReason={newest.data ? undefined : 'Waiting for the newest version to load.'}
              onClick={() => finish({}, true)}
            >
              {rebase.isPending ? 'Applying…' : 'Publish mine on top'}
            </Button>
          </div>
        }
      >
        {newest.isPending && <StateView state="loading" message="Loading the newest version" />}
        {newest.isError && (
          <StateView
            state="failed"
            message={readableError(newest.error, 'The newest version did not load.')}
            action={
              <Button type="button" variant="secondary" onClick={() => reload()}>
                Try again
              </Button>
            }
          />
        )}
        {(moved || stale || busy) && (
          <Moved
            kind={busy ? 'busy' : stale ? 'stale' : 'moved'}
            head={body.head_version}
            onReload={() => (stale ? onStale() : reload())}
          />
        )}
        {newest.data && newest.data.text === null && (
          <Note tone="neutral">
            The newest version was not written in Markdown, so it cannot be compared or opened here.
            You can still publish your text on top of it.
          </Note>
        )}
        {analysis?.refusal && (
          <Note tone="warn">
            {analysis.refusal} Taking the newest version into the editor is not possible, but you
            can still publish yours on top.
          </Note>
        )}
        {analysis?.large && (
          <Note tone="neutral">
            The two texts are too large to compare here. Download yours first if you want to keep a
            copy.
          </Note>
        )}
        {analysis && !analysis.large && (
          <>
            <div style={{ display: 'flex', gap: 16, alignItems: 'center', flexWrap: 'wrap' }}>
              <Segmented
                type="single"
                size="small"
                aria-label="How to compare"
                value={view === 'code' || !analysis.rows ? 'code' : 'visual'}
                onValueChange={(next) => {
                  if (next === 'visual' || next === 'code') setView(next)
                }}
              >
                <Segmented.Item value="visual" disabled={!analysis.rows}>
                  Visual
                </Segmented.Item>
                <Segmented.Item value="code">Code</Segmented.Item>
              </Segmented>
              <span style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
                Your copy compared with version {version}
              </span>
              <ButtonInline
                color="muted"
                onClick={() => downloadMarkdown(mineDraft.title, mineDraft.markdown)}
              >
                Download my text
              </ButtonInline>
            </div>
            {analysis.changes.length === 0 ? (
              <Note tone="neutral">Your copy and version {version} read the same.</Note>
            ) : view === 'code' || !analysis.rows ? (
              <CodeDiff hunks={analysis.hunks} />
            ) : (
              <VisualDiff rows={analysis.rows} />
            )}
          </>
        )}
      </DialogShell>
      <ConfirmAction
        open={confirmSwitch}
        title="Switch to the new version?"
        body={`Your changes in this working copy are discarded and replaced by version ${version ?? ''}. Published versions are not affected.`}
        confirmLabel="Discard mine and switch"
        busyLabel="Switching…"
        busy={rebase.isPending}
        onCancel={() => !rebase.isPending && setConfirmSwitch(false)}
        onConfirm={() => {
          if (!newest.data || newest.data.text === null) return
          finish(
            {
              markdown: newest.data.text,
              ...(newest.data.title ? { title: newest.data.title } : {}),
            },
            false,
          )
        }}
      />
    </>
  )
}

function Moved({
  kind,
  head,
  onReload,
}: {
  kind: 'stale' | 'moved' | 'busy'
  head?: number
  onReload: () => void
}) {
  const heading = {
    stale: 'This working copy changed meanwhile',
    moved: 'Another version was just published',
    busy: 'Someone is publishing right now',
  }[kind]
  const text = {
    stale: 'It was saved from another tab. Pick which text to keep first, then come back here.',
    moved: `Version ${head ?? 'newer'} is now the newest. Load it again and choose again.`,
    busy: 'A new version is still being published. Try again in a moment.',
  }[kind]
  return (
    <Note
      tone="warn"
      heading={heading}
      action={{
        label: kind === 'stale' ? 'Choose between the two texts' : 'Load it again',
        onClick: onReload,
      }}
    >
      {text}
    </Note>
  )
}
