import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'

const ICON = {
  width: 20,
  height: 20,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 2,
} as const

const ROUND = { strokeLinecap: 'round', strokeLinejoin: 'round' } as const

type Card = { key: string; title: string; beta: boolean; body: string; icon: ReactNode }

const CARDS: Card[] = [
  {
    key: 'data',
    title: 'Data packages',
    beta: false,
    body: 'Curated tables, schema, and metric definitions your team registered — documented business rules, synced to your laptop.',
    icon: (
      <svg {...ICON}>
        <ellipse cx="12" cy="5" rx="9" ry="3" />
        <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
        <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
      </svg>
    ),
  },
  {
    key: 'marketplace',
    title: 'Marketplace',
    beta: true,
    body: 'One curated, access-filtered catalog of Claude Code plugins, skills, and agents — Asana, Jira, GitHub, reusable workflows for planning and review — plus a flea market to share your own.',
    icon: (
      <svg {...ICON} {...ROUND}>
        <rect x="3" y="3" width="7" height="7" />
        <rect x="14" y="3" width="7" height="7" />
        <rect x="14" y="14" width="7" height="7" />
        <rect x="3" y="14" width="7" height="7" />
      </svg>
    ),
  },
  {
    key: 'mcp',
    title: 'MCP',
    beta: true,
    body: 'Connect any MCP server; its tools surface in your workspace — materialized into the catalog or called as live passthrough lookups.',
    icon: (
      <svg {...ICON}>
        <circle cx="18" cy="5" r="3" />
        <circle cx="6" cy="12" r="3" />
        <circle cx="18" cy="19" r="3" />
        <line x1="8.59" y1="13.51" x2="15.42" y2="17.49" />
        <line x1="15.41" y1="6.51" x2="8.59" y2="10.49" />
      </svg>
    ),
  },
  {
    key: 'memory',
    title: 'Memory',
    beta: true,
    body: 'Shared analyst knowledge and prior solutions, fed back into Claude’s context on demand.',
    icon: (
      <svg {...ICON}>
        <path d="M12 2a4 4 0 0 1 4 4c0 1.1-.9 2-2 2h-4c-1.1 0-2-.9-2-2a4 4 0 0 1 4-4z" />
        <path d="M12 8v8" />
        <path d="M8 12h8" />
        <circle cx="12" cy="19" r="3" />
      </svg>
    ),
  },
  {
    key: 'anywhere',
    title: 'Use it anywhere',
    beta: true,
    body: 'Beyond your laptop: Cowork on claude.ai, zero-install web chat, and Slack — the same data, plugins, and skills on every surface.',
    icon: (
      <svg {...ICON}>
        <circle cx="12" cy="12" r="10" />
        <line x1="2" y1="12" x2="22" y2="12" />
        <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
      </svg>
    ),
  },
]

export function FeatureCards({ hidden }: { hidden: readonly string[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {CARDS.filter((card) => !hidden.includes(card.key)).map((card) => (
        <div
          className="tw:flex tw:gap-3 tw:rounded-lg tw:border tw:px-4 tw:py-3 tw:text-left"
          style={{
            borderColor: 'rgb(255 255 255 / 0.15)',
            backgroundColor: 'rgb(255 255 255 / 0.1)',
          }}
          key={card.key}
        >
          <div
            className="tw:flex tw:size-10 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-md"
            style={{ backgroundColor: 'rgb(255 255 255 / 0.15)' }}
          >
            {card.icon}
          </div>
          <div className="tw:flex tw:flex-col tw:gap-1">
            <h3 className="tw:flex tw:items-center tw:gap-2 tw:font-semibold tw:text-inherit">
              {card.title}
              {card.beta ? (
                <Badge variant="pill" color="white">
                  Beta
                </Badge>
              ) : null}
            </h3>
            <p className="tw:text-sm" style={{ opacity: 0.9 }}>
              {card.body}
            </p>
          </div>
        </div>
      ))}
    </div>
  )
}
