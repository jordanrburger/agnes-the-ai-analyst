import { Fragment, useId, type ReactNode } from 'react'
import {
  Button,
  ButtonInline,
  Checkbox,
  Popover,
  Select,
  Separator,
  Tooltip,
  TooltipProvider,
  type SelectItem,
} from '@keboola/design'
import { usePointerOpen } from './triggerFocus'
import { LayoutGrid, Rows3, SlidersHorizontal, Table2 } from '@keboola/design/icons'
import { useNarrow } from './useNarrow'
import { Segmented } from './Segmented'

export type DisplayLayout = 'list' | 'grid' | 'table'

const LAYOUTS: Record<DisplayLayout, { label: string; icon: ReactNode }> = {
  list: { label: 'List', icon: <Rows3 aria-hidden size={14} /> },
  grid: { label: 'Grid', icon: <LayoutGrid aria-hidden size={14} /> },
  table: { label: 'Table', icon: <Table2 aria-hidden size={14} /> },
}

const DEFAULT_LAYOUTS: readonly DisplayLayout[] = ['list', 'grid']

const isLayout = (value: string): value is DisplayLayout => value in LAYOUTS

export interface DisplayLayoutChoice {
  value: DisplayLayout
  onChange(next: DisplayLayout): void
  options?: readonly DisplayLayout[]
}

export interface DisplayChoice {
  value: string
  label: string
}

export interface DisplayField {
  key: string
  label: string
  hint?: string
}

export interface DisplaySection {
  key: string
  label: string
  content: ReactNode
}

export interface DisplayMenuProps {
  summary?: string
  sections?: readonly DisplaySection[]
  layout?: DisplayLayoutChoice
  ordering?: { items: readonly DisplayChoice[]; value: string; onChange: (next: string) => void }
  grouping?: {
    items: readonly DisplayChoice[]
    value: string
    onChange: (next: string) => void
    label?: string
  }
  fields?: {
    label: string
    items: readonly DisplayField[]
    shown: readonly string[]
    onChange: (shown: string[]) => void
  }
  changed?: boolean
  onReset?: () => void
  /** Icon-only trigger; on by default at phone width. */
  compact?: boolean
  disabled?: boolean
}

function toItems(choices: readonly DisplayChoice[]): SelectItem[] {
  return choices.map((c) => ({ value: c.value, label: c.label }))
}

function Label({ id, children }: { id: string; children: ReactNode }) {
  return (
    <span id={id} className="tw:text-sm" style={{ color: 'var(--ds-text-secondary)' }}>
      {children}
    </span>
  )
}

function Row({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
      <Label id={id}>{label}</Label>
      {children}
    </div>
  )
}

function DisplayMenuBody({
  summary,
  sections,
  layout,
  ordering,
  grouping,
  fields,
  changed = false,
  onReset,
  compact: compactProp,
  disabled = false,
}: DisplayMenuProps) {
  const narrow = useNarrow()
  const compact = compactProp ?? narrow
  const focus = usePointerOpen()
  const sectionId = useId()
  const name = summary ? `Display · ${summary}` : 'Display'
  const builtIn = Boolean(layout || ordering || grouping || fields)
  const trigger = (
    <Popover.Trigger asChild>
      <Button
        type="button"
        variant="invisible"
        size={compact ? 'icon-sm' : 'small'}
        disabled={disabled}
        aria-label={compact ? `${name}${changed ? ' (changed)' : ''}` : undefined}
        {...focus.triggerProps}
      >
        <SlidersHorizontal aria-hidden size={16} />
        {compact ? null : name}
        {changed && !compact && <span className="tw:sr-only">(changed)</span>}
        {changed && (
          <span
            aria-hidden
            className="tw:inline-block tw:size-1.5 tw:rounded-full"
            style={{ background: 'var(--ds-accent)' }}
          />
        )}
      </Button>
    </Popover.Trigger>
  )
  const toggle = (key: string, on: boolean) => {
    if (!fields) return
    const rest = fields.shown.filter((k) => k !== key)
    fields.onChange(on ? [...rest, key] : rest)
  }
  return (
    <Popover>
      {compact ? (
        <Tooltip tooltip={changed ? `${name} (changed)` : name} triggerAsChild>
          {trigger}
        </Tooltip>
      ) : (
        trigger
      )}
      <Popover.Content
        align="end"
        aria-label="Display"
        collisionPadding={16}
        className={sections ? 'tw:w-96 tw:p-4' : 'tw:w-80 tw:p-4'}
        style={sections ? { maxWidth: 'calc(100vw - 2rem)' } : undefined}
        onCloseAutoFocus={focus.onCloseAutoFocus}
      >
        <div className="tw:flex tw:flex-col tw:gap-4">
          {sections?.map((section, index) => (
            <Fragment key={section.key}>
              {index > 0 && <Separator orientation="horizontal" />}
              <div
                role="group"
                aria-labelledby={`${sectionId}-${section.key}`}
                className="tw:flex tw:flex-col tw:gap-2"
              >
                <Label id={`${sectionId}-${section.key}`}>{section.label}</Label>
                {section.content}
              </div>
            </Fragment>
          ))}
          {sections && sections.length > 0 && builtIn && <Separator orientation="horizontal" />}
          {layout && (
            <Row id="display-layout" label="Layout">
              <Segmented
                type="single"
                size="small"
                aria-labelledby="display-layout"
                value={layout.value}
                onValueChange={(next) => {
                  if (isLayout(next)) layout.onChange(next)
                }}
              >
                {(layout.options ?? DEFAULT_LAYOUTS).map((option) => (
                  <Segmented.Item key={option} value={option} aria-label={LAYOUTS[option].label}>
                    {LAYOUTS[option].icon}
                    {LAYOUTS[option].label}
                  </Segmented.Item>
                ))}
              </Segmented>
            </Row>
          )}
          {ordering && (
            <Row id="display-ordering" label="Ordering">
              <span style={{ width: '12rem' }}>
                <Select
                  aria-labelledby="display-ordering"
                  items={toItems(ordering.items)}
                  value={ordering.value}
                  onValueChange={(next) => {
                    const picked = ordering.items.find((c) => c.value === next)
                    if (picked) ordering.onChange(picked.value)
                  }}
                />
              </span>
            </Row>
          )}
          {grouping && (
            <Row id="display-grouping" label={grouping.label ?? 'Grouping'}>
              <span style={{ width: '12rem' }}>
                <Select
                  aria-labelledby="display-grouping"
                  items={toItems(grouping.items)}
                  value={grouping.value}
                  onValueChange={(next) => {
                    const picked = grouping.items.find((c) => c.value === next)
                    if (picked) grouping.onChange(picked.value)
                  }}
                />
              </span>
            </Row>
          )}
          {fields && (
            <>
              {(layout || ordering || grouping) && <Separator orientation="horizontal" />}
              <div className="tw:flex tw:flex-col tw:gap-2">
                <Label id="display-fields">{fields.label}</Label>
                <div
                  role="group"
                  aria-labelledby="display-fields"
                  className="tw:grid tw:grid-cols-2 tw:gap-x-3 tw:gap-y-2"
                >
                  {fields.items.map((field) => (
                    <Checkbox
                      key={field.key}
                      checked={fields.shown.includes(field.key)}
                      tooltip={field.hint}
                      onCheckedChange={(on) => toggle(field.key, on === true)}
                    >
                      {field.label}
                    </Checkbox>
                  ))}
                </div>
              </div>
            </>
          )}
          {onReset && (
            <span>
              <ButtonInline disabled={!changed} onClick={onReset}>
                Reset to default
              </ButtonInline>
            </span>
          )}
        </div>
      </Popover.Content>
    </Popover>
  )
}

export function DisplayMenu(props: DisplayMenuProps) {
  return (
    <TooltipProvider>
      <DisplayMenuBody {...props} />
    </TooltipProvider>
  )
}
