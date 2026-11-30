import { Button, Checkbox, FormGroup, Label, Select, ToggleGroup } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { DialogShell, Note } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { ArtifactDetailApi, ArtifactVersion } from './api'
import { DiffLines } from './DiffLines'
import { accessRequestHref } from '../artifact-viewer/embed'
import { comparePair, gateText, parseUnified, sortedVersions } from './model'
import { useEmbedFrames } from './useEmbedFrames'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { EmbedPlayerDialog } from '../artifact-embeds/EmbedPlayerDialog'
import { useEmbedPlayer } from '../artifact-embeds/useEmbedPlayer'
import { humanError } from '../../api/errorMessages'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

type Tab = 'changes' | 'side'

export interface CompareDialogProps {
  client: ArtifactDetailApi
  artifactId: string
  readerUrl: string | null | undefined
  versions: ArtifactVersion[]
  initial: [number, number]
  onClose: () => void
}

export function CompareDialog({
  client,
  artifactId,
  readerUrl,
  versions,
  initial,
  onClose,
}: CompareDialogProps) {
  const ids = { older: useId(), newer: useId(), scroll: useId() }
  const [pair, setPair] = useState<[number, number]>(initial)
  const [tab, setTab] = useState<Tab>('changes')
  const [scrollTogether, setScrollTogether] = useState(true)
  const [older, newer] = comparePair(pair[0], pair[1])
  const same = pair[0] === pair[1]
  const diff = useQuery({
    queryKey: ['artifact-detail', artifactId, 'diff', older, newer],
    queryFn: () => client.diff(artifactId, older, newer),
    enabled: !same && tab === 'changes',
  })
  const frames = useEmbedFrames(
    client,
    artifactId,
    readerUrl,
    [older, newer],
    tab === 'side' && !same,
    scrollTogether,
  )
  const player = useEmbedPlayer({
    enabled: artifactEmbedsOn(),
    readerOrigin: originOf(readerUrl),
  })
  const items = sortedVersions(versions).map((v) => ({
    value: String(v.number),
    label: `v${v.number}`,
  }))
  const queries = diff.data?.queries_diff
  const names = queries?.queries
  const nameParts: string[] = names
    ? [
        { label: 'Added', list: names.added },
        { label: 'Removed', list: names.removed },
        { label: 'Changed', list: names.changed },
      ]
        .filter((part) => part.list.length > 0)
        .map((part) => `${part.label}: ${part.list.join(', ')}`)
    : []

  return (
    <DialogShell
      open
      size="wide"
      title="Compare versions"
      onDismiss={onClose}
      actions={
        <Button variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <div className="tw:flex tw:flex-wrap tw:items-end tw:gap-3">
          <FormGroup>
            <Label id={ids.older}>Older version</Label>
            <Select
              aria-labelledby={ids.older}
              items={items}
              value={String(pair[0])}
              onValueChange={(value) => value && setPair([Number(value), pair[1]])}
            />
          </FormGroup>
          <FormGroup>
            <Label id={ids.newer}>Newer version</Label>
            <Select
              aria-labelledby={ids.newer}
              items={items}
              value={String(pair[1])}
              onValueChange={(value) => value && setPair([pair[0], Number(value)])}
            />
          </FormGroup>
          {diff.data && (
            <p className="tw:m-0 tw:text-sm">
              <span style={{ color: 'var(--ds-accent-success-ink)' }}>
                +{diff.data.stats.added}
              </span>{' '}
              <span style={{ color: 'var(--ds-accent-danger-ink)' }}>
                −{diff.data.stats.removed}
              </span>
            </p>
          )}
        </div>
        <ToggleGroup
          type="single"
          aria-label="Comparison view"
          value={tab}
          onValueChange={(value: string) =>
            (value === 'side' || value === 'changes') && setTab(value)
          }
        >
          <ToggleGroup.Item value="side">Side by side</ToggleGroup.Item>
          <ToggleGroup.Item value="changes">Changes</ToggleGroup.Item>
        </ToggleGroup>
        {same ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Pick two different versions.</p>
        ) : tab === 'changes' ? (
          diff.isPending ? (
            <StateView state="loading" message="Comparing versions" />
          ) : diff.isError ? (
            <Note tone="danger">Could not compare these versions: {humanError(diff.error)}</Note>
          ) : (
            <>
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                v{older} → v{newer} · comparing the{' '}
                {diff.data.kind === 'markdown' ? 'Markdown source' : 'built HTML'}
              </p>
              {diff.data.unified.trim() ? (
                <DiffLines lines={parseUnified(diff.data.unified)} />
              ) : (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No differences.</p>
              )}
              {queries && (
                <div className="tw:flex tw:flex-col tw:gap-2">
                  <p className="tw:m-0 tw:text-xs tw:font-semibold tw:text-muted-foreground">
                    Data queries (queries.json)
                  </p>
                  {!queries.changed ? (
                    <p className="tw:m-0 tw:text-sm">The data queries did not change.</p>
                  ) : queries.unified ? (
                    <DiffLines lines={parseUnified(queries.unified)} />
                  ) : (
                    <p className="tw:m-0 tw:text-sm">
                      {nameParts.length ? nameParts.join(' · ') : 'The data queries changed.'}
                    </p>
                  )}
                </div>
              )}
            </>
          )
        ) : !readerUrl ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            No artifacts host is configured, so the versions cannot be rendered here.
          </p>
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-2">
            {frames.gate !== null && (
              <Note
                tone="warn"
                action={
                  frames.gate === 'no_access'
                    ? { label: 'Request access', href: accessRequestHref(readerUrl) ?? readerUrl }
                    : { label: 'Open the artifact ↗', href: readerUrl }
                }
              >
                {gateText(frames.gate)}
              </Note>
            )}
            <div className="tw:flex tw:items-center tw:gap-2">
              <Checkbox
                id={ids.scroll}
                checked={scrollTogether}
                onCheckedChange={setScrollTogether}
              />
              <Label htmlFor={ids.scroll}>Scroll both versions together</Label>
            </div>
            <div className="tw:grid tw:grid-cols-2 tw:gap-3">
              {[
                { key: 'from', number: older, ref: frames.fromRef, src: frames.sources?.from },
                { key: 'to', number: newer, ref: frames.toRef, src: frames.sources?.to },
              ].map((side) => (
                <div key={side.number} className="tw:flex tw:flex-col tw:gap-1">
                  <div className="tw:flex tw:items-center tw:justify-between tw:text-sm">
                    <span className="tw:font-semibold">v{side.number}</span>
                    <AppLink
                      href={`${readerUrl}/v/${encodeURIComponent(String(side.number))}`}
                      external
                      className={TEXT_LINK}
                    >
                      Open
                    </AppLink>
                  </div>
                  <iframe
                    ref={player.frameRef(side.key, side.ref)}
                    title={`Version ${side.number}`}
                    src={side.src}
                    sandbox="allow-scripts"
                    referrerPolicy="no-referrer"
                    className="tw:w-full tw:rounded-md tw:border"
                    style={{ height: '60vh' }}
                  />
                </div>
              ))}
            </div>
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
              A read-only preview: live data and the reader menu load only when a version is opened
              on its own.
            </p>
          </div>
        )}
      </div>
      <EmbedPlayerDialog player={player} />
    </DialogShell>
  )
}

const originOf = (url: string | null | undefined): string => {
  if (!url) return ''
  try {
    return new URL(url).origin
  } catch {
    return ''
  }
}
