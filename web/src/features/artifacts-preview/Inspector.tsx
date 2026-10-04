import { Button, TextInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { FactList, SidePanel, StateView, type Fact } from '../../patterns'
import { KEYS, type PreviewApi } from './api'
import { accessCopy, editedText } from './format'
import type { AccessLabel, ArtifactDetailData, ArtifactRowData, Facets } from './types'

const MUTED = { color: 'var(--ds-text-secondary)' }

interface Model {
  id: string
  title: string
  summary: string | null
  ownerName: string | null
  madeBy: string | null
  access: AccessLabel | null
  version: number | null
  opens: number | null
  openComments: number | null
  topics: string[]
  url: string | null
  updatedAt: string | null
  mine: boolean
  labels: string[] | null
}

function accessFromDetail(d: ArtifactDetailData): AccessLabel | null {
  if (d.visibility === 'public') return 'public'
  if (d.visibility === 'instance' && d.instance_audience === 'everyone') return 'everyone'
  return null
}

export function modelFromRow(row: ArtifactRowData, userId: string | null): Model {
  return {
    id: row.id,
    title: row.title || 'Untitled',
    summary: row.head_summary ?? null,
    ownerName: row.owner_name || row.owner_email || null,
    madeBy: row.created_by_agent_name ?? null,
    access: row.access_label ?? null,
    version: row.head_version ?? null,
    opens: row.opens_total ?? null,
    openComments: row.open_comments ?? null,
    topics: row.head_topics?.length ? row.head_topics : (row.head_keywords ?? []),
    url: row.url ?? null,
    updatedAt: row.updated_at ?? null,
    mine: userId !== null && row.owner_user_id === userId,
    labels: row.my_tags ?? [],
  }
}

export function modelFromDetail(
  d: ArtifactDetailData,
  userId: string | null,
  facets: Facets | undefined,
): Model {
  const owner = facets?.owners.find((o) => o.user_id === d.owner_user_id)
  return {
    id: d.id,
    title: d.title || 'Untitled',
    summary: d.head_summary ?? null,
    ownerName: owner?.name || null,
    madeBy: null,
    access: accessFromDetail(d),
    version: d.head_version ?? null,
    opens: null,
    openComments: null,
    topics: d.head_keywords ?? [],
    url: d.url ?? null,
    updatedAt: d.updated_at ?? null,
    mine: userId !== null && d.owner_user_id === userId,
    labels: null,
  }
}

interface InspectorProps {
  id: string
  row?: ArtifactRowData
  api: PreviewApi
  facets?: Facets
  currentUserId: string | null
  onClose: () => void
  onTag: (id: string, body: { add?: string[]; remove?: string[] }) => void
}

export function Inspector({ id, row, api, facets, currentUserId, onClose, onTag }: InspectorProps) {
  const [label, setLabel] = useState('')
  const detail = useQuery({
    queryKey: KEYS.detail(id),
    queryFn: () => api.detail(id),
    enabled: !row,
  })

  let model: Model | null = null
  if (row) model = modelFromRow(row, currentUserId)
  else if (detail.data) model = modelFromDetail(detail.data, currentUserId, facets)

  const facts: Fact[] = model
    ? [
        { label: 'Owner', value: model.ownerName ?? '—' },
        ...(model.madeBy ? [{ label: 'Made by', value: model.madeBy }] : []),
        { label: 'Access', value: accessCopy(model.access, model.mine) },
        { label: 'Version', value: model.version === null ? '—' : `v${model.version}` },
        { label: 'Edited', value: editedText(model.updatedAt) },
        ...(model.opens !== null ? [{ label: 'Opens', value: String(model.opens) }] : []),
        ...(model.openComments !== null
          ? [{ label: 'Open comments', value: String(model.openComments) }]
          : []),
      ]
    : []

  const add = () => {
    const value = label.trim()
    if (!value || !model) return
    onTag(model.id, { add: [value] })
    setLabel('')
  }

  return (
    <SidePanel
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={model?.title ?? 'Artifact'}
      subtitle={model?.summary ?? undefined}
      footer={
        model?.url ? (
          <Button asChild>
            <a href={model.url}>Open</a>
          </Button>
        ) : undefined
      }
    >
      {!model && detail.isPending && <StateView state="loading" message="Loading artifact…" />}
      {!model && detail.isError && (
        <StateView state="not_found" message="This artifact is not available to you." />
      )}
      {model && (
        <div className="tw:flex tw:flex-col tw:gap-5">
          <FactList facts={facts} />
          <section aria-label="Topics">
            <h3 className="tw:mb-1 tw:text-xs tw:font-semibold tw:uppercase" style={MUTED}>
              Topics
            </h3>
            {model.topics.length > 0 ? (
              <p>{model.topics.map((t) => `#${t}`).join('  ')}</p>
            ) : (
              <p style={MUTED}>No topics yet.</p>
            )}
          </section>
          {model.labels !== null && (
            <section aria-label="My labels">
              <h3 className="tw:mb-1 tw:text-xs tw:font-semibold tw:uppercase" style={MUTED}>
                My labels
              </h3>
              <ul className="tw:mb-2 tw:flex tw:flex-wrap tw:gap-1.5">
                {model.labels.map((tag) => (
                  <li key={tag}>
                    <Button
                      type="button"
                      variant="outline"
                      size="small"
                      aria-label={`Remove label ${tag}`}
                      onClick={() => onTag(model.id, { remove: [tag] })}
                    >
                      {tag} <span aria-hidden="true">×</span>
                    </Button>
                  </li>
                ))}
              </ul>
              <div className="tw:flex tw:gap-2">
                <TextInput
                  aria-label="New label"
                  placeholder="Add a label"
                  sizing="small"
                  value={label}
                  onValueChange={setLabel}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') add()
                  }}
                />
                <Button type="button" size="small" variant="outline" onClick={add}>
                  Add label
                </Button>
              </div>
            </section>
          )}
        </div>
      )}
    </SidePanel>
  )
}
