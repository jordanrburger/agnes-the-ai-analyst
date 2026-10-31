import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { ApiClient } from '../../api/client'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { AccessExtras } from './AccessExtras'
import { CommentRules } from './CommentRules'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi, type SharedGroup } from './api'
import { RULES, reachChoices, reachOf, roleLabel, rulesOf } from './access'

export interface AccessSectionProps {
  api: ApiClient
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  groups: SharedGroup[]
  ownerLabel: string
  brand: string
  publicLinks: boolean
  canShare: boolean
  canEditRules: boolean
  showPeopleSummary?: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

const membersText = (members: number | null | undefined) =>
  members == null ? '' : ` · ${members} ${members === 1 ? 'member' : 'members'}`

export function AccessSection({
  api,
  client,
  artifact,
  groups,
  ownerLabel,
  brand,
  publicLinks,
  canShare,
  canEditRules,
  showPeopleSummary = false,
  open: controlledOpen,
  onOpenChange,
}: AccessSectionProps) {
  const queryClient = useQueryClient()
  const [localOpen, setLocalOpen] = useState(false)
  const open = controlledOpen ?? localOpen
  const setOpen = (next: boolean) => {
    setLocalOpen(next)
    onOpenChange?.(next)
  }
  const [extraDirty, setExtraDirty] = useState(false)
  const reach = reachChoices(brand, true).find((c) => c.value === reachOf(artifact, publicLinks))
  const shareable = useQuery({
    queryKey: KEYS.shareGroups,
    queryFn: () => client.shareGroups(),
    enabled: canShare,
  })
  const people = useQuery({
    queryKey: KEYS.share(artifact.id),
    queryFn: () => client.shareState(artifact.id),
    enabled: canShare && showPeopleSummary,
  })
  const foreign = (group: SharedGroup) =>
    canShare &&
    !group.is_everyone &&
    shareable.data !== undefined &&
    !shareable.data.some((target) => target.id === group.id)
  const remove = useMutation({
    mutationFn: (groupId: string) => client.removeGroup(artifact.id, groupId),
    onSuccess: () => {
      toast.success('Group access saved')
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifact.id), exact: true })
    },
  })
  const rules = rulesOf(artifact)
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0">
        Owner: <strong>{ownerLabel}</strong> — full control.
      </p>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0 tw:font-semibold">Groups with access</p>
        {groups.length === 0 ? (
          <p className="tw:m-0 tw:text-muted-foreground">Not shared with any group yet.</p>
        ) : (
          groups.map((group) => (
            <div key={group.id} className="tw:flex tw:items-center tw:gap-2">
              <span>
                {group.name}
                <span className="tw:text-muted-foreground">
                  {group.is_everyone ? ' · everyone signed in' : membersText(group.members)}
                </span>
              </span>
              <Badge
                variant="pill"
                color={group.level && group.level !== 'read' ? 'blue-inverse' : 'gray-inverse'}
              >
                {roleLabel(group.level)}
              </Badge>
              {foreign(group) && (
                <Button
                  variant="danger"
                  size="small"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(group.id)}
                >
                  Remove
                </Button>
              )}
            </div>
          ))
        )}
        {groups.some(foreign) && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            Shared by an admin or a previous owner — you can remove it; only an admin can change its
            role.
          </p>
        )}
        {remove.error && (
          <Note tone="danger" role="alert">
            Could not save the groups: {remove.error.message}
          </Note>
        )}
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          <strong>Reader</strong> — reads. <strong>Commenter</strong> — reads and comments.{' '}
          <strong>Editor</strong> — publishes new versions and changes settings.
        </p>
      </div>
      {canShare && showPeopleSummary && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <p className="tw:m-0 tw:font-semibold">People with access</p>
          {people.data ? (
            people.data.users?.length ? (
              <p className="tw:m-0">
                {people.data.users.length === 1
                  ? '1 person has direct access.'
                  : `${people.data.users.length} people have direct access.`}
              </p>
            ) : (
              <p className="tw:m-0 tw:text-muted-foreground">
                Not shared with any person directly yet.
              </p>
            )
          ) : people.isError ? (
            <Note tone="danger" role="alert">
              Could not load the people with access.{' '}
              <Button variant="secondary" size="small" onClick={() => void people.refetch()}>
                Try again
              </Button>
            </Note>
          ) : (
            <StateView state="loading" message="Loading people…" />
          )}
          <div>
            <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
              Manage people
            </Button>
          </div>
        </div>
      )}
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0 tw:font-semibold">Who can open the link</p>
        <p className="tw:m-0">
          {reach?.title} — <span className="tw:text-muted-foreground">{reach?.description}</span>
        </p>
      </div>
      {canEditRules && !canShare ? (
        <CommentRules client={client} artifact={artifact} />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <p className="tw:m-0 tw:font-semibold">How others can contribute</p>
          {RULES.map((rule) => (
            <p key={rule.key} className="tw:m-0">
              {rules[rule.key] ? rule.on : rule.off}
            </p>
          ))}
        </div>
      )}
      {canShare && (
        <div>
          <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
            Share
          </Button>
        </div>
      )}
      {canShare && open && (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'artifact',
            resourceId: artifact.id,
            title: artifact.title ?? '',
          }}
          extraDirty={extraDirty}
          onClose={() => {
            setExtraDirty(false)
            setOpen(false)
          }}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifact.id), exact: true })
          }}
          extra={
            <AccessExtras
              client={client}
              artifact={artifact}
              brand={brand}
              publicLinks={publicLinks}
              onDirtyChange={setExtraDirty}
            />
          }
        />
      )}
    </div>
  )
}
