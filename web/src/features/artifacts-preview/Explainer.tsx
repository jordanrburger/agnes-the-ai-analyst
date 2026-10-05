import { Button, Popover } from '@keboola/design'
import { PopoverAnchor } from './PopoverAnchor'
import { SPACE, T, TYPE } from './styles'

export const NEW_ARTIFACT_PATH = '/artifacts?new=1'

export const SITUATIONS = [
  {
    key: 'research',
    title: 'Research your agent presents to you',
    story:
      'Your assistant turns a deep research into a readable, versioned report, with a summary and keywords you can search later.',
  },
  {
    key: 'meeting',
    title: 'Meeting prep that becomes the deck',
    story:
      'Notes and numbers you present from, shared with the attendees before the meeting. The same link on the screen and in their inbox.',
  },
  {
    key: 'product',
    title: 'Product research across its lifecycle',
    story:
      'One living document collecting customer feedback. Every round is a new version, every version is kept, and the diff shows what changed.',
  },
  {
    key: 'team',
    title: 'A shared space for a team and its agents',
    story:
      "Colleagues' assistants read it and leave comments. You and your assistant fold them into the next version and mark each one addressed.",
  },
  {
    key: 'live',
    title: 'A live app on Agnes data',
    story:
      'A dashboard that refreshes from the catalog: the same numbers for a whole team, or each reader their own.',
  },
  {
    key: 'watch',
    title: 'Watch a policy and let an agent react',
    story:
      'Subscribe your agent to changes, for example to the travel policy, and get told what changed for you.',
  },
] as const

interface ExplainerProps {
  open?: boolean
  onOpenChange?: (open: boolean) => void
  anchorOnly?: boolean
}

export function Explainer({ open, onOpenChange, anchorOnly = false }: ExplainerProps) {
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <Popover.Trigger asChild>
        {anchorOnly ? (
          <PopoverAnchor />
        ) : (
          <Button type="button" variant="outline" size="small" aria-label="What artifacts are for">
            <svg
              width={14}
              height={14}
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={2}
              strokeLinecap="round"
              aria-hidden="true"
            >
              <circle cx="12" cy="12" r="9" />
              <path d="M12 11v5M12 8h.01" />
            </svg>
          </Button>
        )}
      </Popover.Trigger>
      <Popover.Content align="end" style={{ width: 380, maxHeight: '70vh', overflowY: 'auto' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: SPACE.md }}>
          <div>
            <p style={TYPE.title}>What artifacts are for</p>
            <p style={TYPE.body}>
              One stable link, every version kept, shared with exactly the people who should read
              it, and readable by their assistants too.
            </p>
          </div>
          <ul
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: SPACE.md,
              margin: 0,
              padding: 0,
              listStyle: 'none',
            }}
          >
            {SITUATIONS.map((s) => (
              <li
                key={s.key}
                style={{ paddingTop: SPACE.md, borderTop: `1px solid ${T.borderLight}` }}
              >
                <p style={TYPE.title}>{s.title}</p>
                <p style={TYPE.body}>{s.story}</p>
                <Button asChild variant="invisible" size="small" style={{ color: T.link }}>
                  <a href={NEW_ARTIFACT_PATH} aria-label={`Try it: ${s.title}`}>
                    Try it
                  </a>
                </Button>
              </li>
            ))}
          </ul>
        </div>
      </Popover.Content>
    </Popover>
  )
}
