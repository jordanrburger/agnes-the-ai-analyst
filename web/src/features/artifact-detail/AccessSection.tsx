import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { LongList, Note, QUICK_FILTER_THRESHOLD, StateView, matchesAllTerms } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { ApiClient } from '../../api/client'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { AccessEndNote } from './AccessEndField'
import { AccessExtras } from './AccessExtras'
import { CommentRules } from './CommentRules'
import {
  KEYS,
  type ArtifactDetail,
  type ArtifactDetailApi,
  type SharedGroup,
  type SharedPerson,
} from './api'
import { RULES, reachChoices, reachOf, roleLabel, rulesOf } from './access'
import { peopleCount as peopleCountText } from './model'
import { pluralize } from '../../patterns/pluralize'
import { humanError } from '../../api/errorMessages'

export interface AccessSectionProps {
  api: ApiClient
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  groups: SharedGroup[]
  people: SharedPerson[]
  peopleCount: number
  ownerLabel: string
  isOwner: boolean
  brand: string
  publicLinks: boolean
  canShare: boolean
  canEditRules: boolean
  open?: boolean
  onOpenChange?: (open: boolean) => void
  onShare?: () => void
}

const membersText = (members: number | null | undefined) =>
  members == null ? '' : ` · ${pluralize(members, 'member')}`

export function AccessSection({
  api,
  client,
  artifact,
  groups,
  people,
  peopleCount,
  ownerLabel,
  isOwner,
  brand,
  publicLinks,
  canShare,
  canEditRules,
  open: controlledOpen,
  onOpenChange,
  onShare,
}: AccessSectionProps) {
  const queryClient = useQueryClient()
  const [localOpen, setLocalOpen] = useState(false)
  const open = controlledOpen ?? localOpen
  const setOpen = (next: boolean) => {
    setLocalOpen(next)
    onOpenChange?.(next)
  }
  const [extraDirty, setExtraDirty] = useState(false)
  const current = reachOf(artifact, publicLinks)
  const reach = reachChoices(brand, true).find((c) => c.value === current)
  const shareable = useQuery({
    queryKey: KEYS.shareGroups,
    queryFn: () => client.shareGroups(),
    enabled: canShare,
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
            Could not save the groups: {humanError(remove.error)}
          </Note>
        )}
        {people.length > 0 || canShare ? (
          <>
            <p className="tw:m-0 tw:font-semibold">People with access</p>
            {people.length === 0 ? (
              <p className="tw:m-0 tw:text-muted-foreground">
                Not shared with any person directly yet.
              </p>
            ) : (
              <LongList
                rows={people}
                noun={{ one: 'person', other: 'people' }}
                searchFrom={QUICK_FILTER_THRESHOLD}
                matches={(person, term) => matchesAllTerms(person.name, term)}
              >
                {(visible, state) =>
                  state === 'nothing_found' ? (
                    <StateView state="nothing_found" message="No person with access matches." />
                  ) : (
                    visible.map((person) => (
                      <div key={person.user_id} className="tw:flex tw:items-center tw:gap-2">
                        <span>{person.name}</span>
                        <Badge
                          variant="pill"
                          color={person.level !== 'read' ? 'blue-inverse' : 'gray-inverse'}
                        >
                          {roleLabel(person.level)}
                        </Badge>
                      </div>
                    ))
                  )
                }
              </LongList>
            )}
          </>
        ) : (
          peopleCount > 0 && <p className="tw:m-0">{peopleCountText(peopleCount)}.</p>
        )}
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          <strong>Reader</strong> — reads. <strong>Commenter</strong> — reads and comments.{' '}
          <strong>Editor</strong> — publishes new versions and changes settings.
        </p>
      </div>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0 tw:font-semibold">Who can open the link</p>
        <p className="tw:m-0">
          {reach?.title} — <span className="tw:text-muted-foreground">{reach?.description}</span>
        </p>
        <AccessEndNote
          endsAt={
            current === 'public'
              ? artifact.public_link_ends_at
              : current === 'everyone'
                ? artifact.everyone_ends_at
                : null
          }
        />
      </div>
      {canEditRules ? (
        <CommentRules client={client} artifact={artifact} />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <p className="tw:m-0 tw:font-semibold">Collaboration settings</p>
          {RULES.filter((rule) => rule.key in rules).map((rule) => (
            <p key={rule.key} className="tw:m-0">
              {rules[rule.key] ? rule.on : rule.off}
            </p>
          ))}
        </div>
      )}
      {canShare && (
        <div>
          <Button
            variant="secondary"
            size="small"
            onClick={() => (onShare ? onShare() : setOpen(true))}
          >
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
            editPeople: true,
            linkUrl: artifact.share_url ?? artifact.url ?? null,
            linkPassword: Boolean(artifact.has_password),
            publicLinks,
            linkOwner: { name: ownerLabel, you: isOwner },
            linkTitle: artifact.title || 'Untitled artifact',
          }}
          extraDirty={extraDirty}
          findPeople={client.searchPeople}
          owner={ownerLabel ? { name: ownerLabel, you: false } : undefined}
          onClose={() => {
            setExtraDirty(false)
            setOpen(false)
          }}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifact.id), exact: true })
          }}
          extra={(people) => (
            <AccessExtras
              client={client}
              artifact={artifact}
              brand={brand}
              publicLinks={publicLinks}
              people={people}
              onDirtyChange={setExtraDirty}
            />
          )}
        />
      )}
    </div>
  )
}
