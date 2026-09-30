import { ToggleGroup } from '@keboola/design'
import { useEffect, useState, type ReactNode } from 'react'
import { syncScheduleFacts } from './format'
import type { Marketplace, Plugin } from './types'

function safeHomepage(href: string | null | undefined): string | null {
  if (!href) return null
  try {
    const url = new URL(href)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null
  } catch {
    return null
  }
}

const REACH_HELP_TEXT =
  'Whether this plugin exists on this instance. Off: hidden everywhere, even from groups granted it on Access. Available: it can be granted, and the groups granted it get it. Off is also set by the nightly sync when the marketplace marks a plugin deprecated. Who gets an available plugin is decided on Access.'

export interface DetailsSheetProps {
  marketplace: Marketplace
  plugins: Plugin[] | undefined
  loading: boolean
  error: string | null
  reachBusyPlugin: string | null
  onRequestToggle: (plugin: Plugin) => void
}

function PluginItem({
  plugin,
  reachBusy,
  onRequestToggle,
}: {
  plugin: Plugin
  reachBusy: boolean
  onRequestToggle: (plugin: Plugin) => void
}) {
  const reach = plugin.admin_disabled ? 'off' : 'available'
  const meta: ReactNode[] = []
  if (plugin.author_name) meta.push(`by ${plugin.author_name}`)
  if (plugin.category) meta.push(`category: ${plugin.category}`)
  const homepage = safeHomepage(plugin.homepage)
  if (homepage)
    meta.push(
      <a href={homepage} target="_blank" rel="noopener noreferrer">
        homepage ↗
      </a>,
    )

  return (
    <div className="plugin-item">
      <div className="plugin-item-head">
        <span className="plugin-name">{plugin.name}</span>
        {plugin.source_type && <span className="plugin-source">{plugin.source_type}</span>}
        {plugin.version && <span className="plugin-version">{plugin.version}</span>}
        {plugin.admin_disabled && (
          <span
            className="plugin-disabled-pill"
            title="Admin-disabled — hidden from every user across all served surfaces, including anyone granted it on Access. If the marketplace's metadata marks this plugin deprecated, sync re-disables it automatically on every run."
          >
            DISABLED
          </span>
        )}
        {plugin.deprecated && (
          <span
            className="plugin-disabled-pill"
            title={[
              'Upstream marketplace-metadata.json marks this plugin deprecated — sync re-disables it automatically.',
              plugin.deprecation_note || '',
              plugin.replacement ? `Replacement: ${plugin.replacement}` : '',
            ]
              .filter(Boolean)
              .join(' ')}
          >
            DEPRECATED
          </span>
        )}
        <span className="spacer" />
        <span className="plugin-controls">
          <ToggleGroup
            type="single"
            value={reach}
            disabled={reachBusy}
            onValueChange={(value) => {
              if (!value || value === reach) return
              onRequestToggle(plugin)
            }}
            aria-label="Is this plugin available here"
          >
            <ToggleGroup.Item
              value="off"
              title="Hidden everywhere, even from groups granted it on Access."
            >
              Off
            </ToggleGroup.Item>
            <ToggleGroup.Item
              value="available"
              title="It exists here and can be granted on Access. The groups granted it get it."
            >
              Available
            </ToggleGroup.Item>
          </ToggleGroup>
          <span
            className="plugin-help-icon"
            tabIndex={0}
            role="img"
            aria-label="What do Off and Available mean?"
            title={REACH_HELP_TEXT}
          >
            ⓘ
          </span>
        </span>
      </div>
      {plugin.description && <div className="plugin-desc">{plugin.description}</div>}
      {meta.length > 0 && (
        <div className="plugin-meta">
          {meta.map((item, i) => (
            <span key={i}>
              {i > 0 && ' · '}
              {item}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

export function DetailsSheetBody({
  marketplace,
  plugins,
  loading,
  error,
  reachBusyPlugin,
  onRequestToggle,
}: DetailsSheetProps) {
  const [facts, setFacts] = useState(() => syncScheduleFacts(marketplace))
  useEffect(() => {
    setFacts(syncScheduleFacts(marketplace))
  }, [marketplace])

  if (loading) {
    return <div className="empty">Loading…</div>
  }
  if (error) {
    return (
      <div className="empty" style={{ color: 'var(--ds-accent-danger-ink)' }}>
        Failed to load plugins: {error}
      </div>
    )
  }
  return (
    <div className="marketplace-details">
      <p className="sub">
        {facts.syncable ? `${facts.cadence} (next: ${facts.next}). ${facts.status}` : facts.cadence}
      </p>
      {!plugins || plugins.length === 0 ? (
        <div className="empty">No plugins discovered on the last sync.</div>
      ) : (
        plugins.map((p) => (
          <PluginItem
            key={p.name}
            plugin={p}
            reachBusy={reachBusyPlugin === p.name}
            onRequestToggle={onRequestToggle}
          />
        ))
      )}
    </div>
  )
}
