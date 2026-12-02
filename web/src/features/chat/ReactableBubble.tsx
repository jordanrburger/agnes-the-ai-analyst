import { DropdownMenu } from '../../patterns/DropdownMenu'
import { CopyIcon, EllipsisIcon, ReplyIcon, SmileIcon, SmilePlusIcon } from '@keboola/design/icons'
import { useState, type MouseEvent, type ReactNode } from 'react'
import { IconButton } from '../../patterns/IconButton'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import { copyText } from '../../patterns/useCopy'
import { useNarrow } from '../../patterns/useNarrow'
import {
  canReactTo,
  useBubbleActions,
  type BubbleActionsApi,
  type BubbleTarget,
} from './bubbleActions'
import { plainAnswerText } from './plainCopy'

const HOVER_REVEAL = ' tw:opacity-0 tw:group-hover:opacity-100 tw:group-focus-within:opacity-100'
const ROW = 6

const removeLabel = (emoji: string) => `Remove your ${emoji} reaction`

const EmojiItem = ({
  emoji,
  chosen,
  onPick,
}: {
  emoji: string
  chosen: string | null
  onPick: (emoji: string) => void
}) => (
  <DropdownMenu.Item
    aria-label={emoji === chosen ? removeLabel(emoji) : `React with ${emoji}`}
    onSelect={() => onPick(emoji)}
  >
    <span className="tw:text-xl tw:leading-none">{emoji}</span>
  </DropdownMenu.Item>
)

const rows = (list: readonly string[]) =>
  Array.from({ length: Math.ceil(list.length / ROW) }, (_, at) =>
    list.slice(at * ROW, at * ROW + ROW),
  )

const ReactionItems = ({
  api,
  chosen,
  onPick,
}: {
  api: BubbleActionsApi
  chosen: string | null
  onPick: (emoji: string) => void
}) => (
  <DropdownMenu.Group aria-label="React" className="tw:flex tw:items-center tw:gap-0.5">
    {api.quick.map((emoji) => (
      <EmojiItem key={emoji} emoji={emoji} chosen={chosen} onPick={onPick} />
    ))}
    {api.more.length > 0 && (
      <DropdownMenu.Sub>
        <DropdownMenu.SubTrigger aria-label="More reactions">
          <SmilePlusIcon aria-hidden size={18} />
        </DropdownMenu.SubTrigger>
        <DropdownMenu.SubContent>
          {rows(api.more).map((row) => (
            <DropdownMenu.Group
              key={row.join('')}
              aria-label="More reactions"
              className="tw:flex tw:items-center tw:gap-0.5"
            >
              {row.map((emoji) => (
                <EmojiItem key={emoji} emoji={emoji} chosen={chosen} onPick={onPick} />
              ))}
            </DropdownMenu.Group>
          ))}
        </DropdownMenu.SubContent>
      </DropdownMenu.Sub>
    )}
  </DropdownMenu.Group>
)

export const ReactableBubble = ({
  target,
  extra = [],
  children,
}: {
  target: BubbleTarget | null
  extra?: readonly OverflowMenuItem[]
  children: ReactNode
}) => {
  const api = useBubbleActions()
  const touch = useNarrow('(hover: none)')
  const [menu, setMenu] = useState(false)
  const [picker, setPicker] = useState(false)
  if (!api || !target) return <>{children}</>
  const own = target.own === true
  const replyable = canReactTo(api, target)
  const reactable = replyable && !own
  const chosen = reactable ? api.reactionOf(target.turnId, target.anchor) : null
  const pick = (emoji: string) => api.react(target, emoji === chosen ? null : emoji)
  const openMenu = (event: MouseEvent<HTMLDivElement>) => {
    if (window.getSelection()?.toString().trim()) return
    event.preventDefault()
    setPicker(false)
    setMenu(true)
  }
  const reveal = touch || menu || picker ? '' : HOVER_REVEAL
  const reactions = reactable ? (
    <ReactionItems api={api} chosen={chosen} onPick={pick} />
  ) : undefined
  const copy: OverflowMenuItem = {
    label: 'Copy',
    icon: <CopyIcon />,
    onSelect: () =>
      void copyText(own ? target.copy : plainAnswerText(target.copy) || target.copy, {
        copied: 'Message copied',
      }),
  }
  const reply: OverflowMenuItem = {
    label: 'Reply',
    icon: <ReplyIcon />,
    keepFocus: true,
    onSelect: () => api.reply(target),
  }
  const answerItems = extra.map((item, at) => (at === 0 ? { ...item, separator: true } : item))
  return (
    <div
      className={`tw:group tw:flex tw:max-w-full tw:items-center tw:gap-1${own ? ' tw:flex-row-reverse' : ''}`}
      data-own-bubble={own ? '' : undefined}
      onContextMenu={openMenu}
    >
      <div
        className={`tw:relative tw:flex tw:min-w-0 tw:flex-col${own ? ' tw:max-w-[min(85%,40rem)] tw:items-end' : ' tw:items-start'}${chosen ? ' tw:pb-6' : ''}`}
      >
        {children}
        {chosen && (
          <div className="tw:absolute tw:bottom-0 tw:left-2 tw:rounded-full tw:bg-background">
            <div className="tw:overflow-hidden tw:rounded-full tw:bg-info-subtle tw:p-0.5">
              <IconButton
                label={removeLabel(chosen)}
                variant="invisible"
                size="icon-sm"
                onClick={() => api.react(target, null)}
              >
                <span className="tw:text-sm tw:leading-none">{chosen}</span>
              </IconButton>
            </div>
          </div>
        )}
      </div>
      <div
        className={`tw:flex tw:shrink-0 tw:items-center tw:gap-0.5 tw:transition-opacity${reveal}`}
      >
        {reactable && !touch && (
          <OverflowMenu
            label="React"
            items={[]}
            header={reactions}
            align="start"
            open={picker}
            onOpenChange={setPicker}
            trigger={
              <IconButton label="React" variant="invisible" size="icon-sm">
                <SmileIcon aria-hidden size={16} />
              </IconButton>
            }
          />
        )}
        {replyable && !touch && (
          <IconButton
            label="Reply"
            variant="invisible"
            size="icon-sm"
            onClick={() => api.reply(target)}
          >
            <ReplyIcon aria-hidden size={16} />
          </IconButton>
        )}
        <OverflowMenu
          label="More actions"
          header={reactions}
          align="start"
          open={menu}
          onOpenChange={setMenu}
          trigger={
            <IconButton label="More actions" variant="invisible" size="icon-sm">
              <EllipsisIcon aria-hidden size={16} />
            </IconButton>
          }
          items={[...(replyable ? [reply] : []), copy, ...answerItems]}
        />
      </div>
    </div>
  )
}
