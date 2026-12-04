import { Button, Popover } from '@keboola/design'
import {
  Bell,
  Bot,
  CalendarDays,
  ChartLine,
  Check,
  FileText,
  Inbox,
  LayoutDashboard,
  LayoutTemplate,
  ListChecks,
  Plus,
  RotateCcw,
  SlidersHorizontal,
} from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { LandingArrangeBar, LandingArrangeMenu } from '../../patterns/LandingArrange'
import { LandingToggles } from '../../patterns/LandingPage'
import { usePointerOpen } from '../../patterns/triggerFocus'
import type { ConnectionSource } from '../my-connections/api'
import { ALL_FEATURES, type HomeFeatures, type homeDashboardApi } from './api'
import {
  COLUMN_SECTIONS,
  columnOrder,
  layoutPresets,
  presetOf,
  sectionAvailable,
  sectionDescription,
  sectionLabel,
  sectionOn,
  sectionOrder,
  todaySources,
  toggled,
  withPreset,
  type HomeLayout,
  type HomeSection,
  type LayoutPreset,
} from './homeLayout'
import { AddTileDialog } from './AddTileDialog'

const SECTION_ICON: Record<HomeSection, ReactNode> = {
  numbers: <ChartLine size={16} />,
  needs: <Bell size={16} />,
  today: <CalendarDays size={16} />,
  tasks: <ListChecks size={16} />,
  new: <Inbox size={16} />,
  pickup: <FileText size={16} />,
  done: <Bot size={16} />,
  triage: <Bell size={16} />,
}

export function CustomizeLink({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="invisible" size="small" aria-label="Customize" onClick={onClick}>
      <LayoutDashboard size={16} aria-hidden />
      <span className="landing-hero__aside-label">Customize</span>
    </Button>
  )
}

export function TodaySources({
  layout,
  onChange,
  connections,
}: {
  layout: HomeLayout
  onChange: (layout: HomeLayout) => void
  connections: ConnectionSource[] | null | undefined
}) {
  const focus = usePointerOpen()
  return (
    <Popover>
      <Popover.Trigger asChild>
        <Button variant="invisible" size="small" {...focus.triggerProps}>
          <SlidersHorizontal size={14} aria-hidden />
          Sources
        </Button>
      </Popover.Trigger>
      <Popover.Content
        align="end"
        collisionPadding={16}
        className="tw:w-80 tw:p-4"
        onCloseAutoFocus={focus.onCloseAutoFocus}
      >
        <p className="tw:m-0 tw:mb-1 tw:text-sm tw:font-medium">Show in Today</p>
        <LandingToggles
          label="Show in Today"
          items={todaySources(layout, connections)}
          onToggle={(key, on) => onChange(toggled(layout, key, on))}
        />
      </Popover.Content>
    </Popover>
  )
}

export interface AddNumberEntry {
  client: ReturnType<typeof homeDashboardApi>
  brand: string
  onTrack?: (text: string) => void
}

export function HomeArrangeBar({
  layout,
  onLayout,
  onReset,
  onDone,
  onCancel,
  features = ALL_FEATURES,
  numbers,
  column = false,
  isAdmin = true,
}: {
  layout: HomeLayout
  onLayout: (layout: HomeLayout, message?: string) => void
  onReset: () => void
  onDone: () => void
  onCancel?: () => void
  features?: HomeFeatures
  numbers?: AddNumberEntry
  column?: boolean
  isAdmin?: boolean
}) {
  const [adding, setAdding] = useState(false)
  const canAddNumber = numbers && sectionAvailable(features, 'numbers')
  const hidden = (column ? columnOrder(layout) : sectionOrder(layout)).filter(
    (key) =>
      sectionAvailable(features, key) &&
      !sectionOn(layout, key) &&
      (!column || COLUMN_SECTIONS.includes(key)) &&
      (key !== 'triage' || isAdmin),
  )
  const current = presetOf(layout, features)
  const presets = layoutPresets(features)
  return (
    <LandingArrangeBar
      title="Arranging Home"
      hint={
        column
          ? 'Drag sections and numbers into your order. Home keeps it as you set it.'
          : 'Drag sections and numbers by their handles, hide what you don’t need'
      }
    >
      {!column && (
        <LandingArrangeMenu
          label="Layouts"
          heading="Start from a layout"
          icon={<LayoutTemplate size={14} aria-hidden />}
          options={presets.map((preset) => ({
            key: preset.key,
            label: preset.label,
            description: preset.description,
            current: preset.key === current,
          }))}
          onSelect={(key) => {
            const preset = presets.find((p) => p.key === key)
            onLayout(
              withPreset(layout, key as LayoutPreset),
              `${preset?.label ?? 'Layout'} applied`,
            )
          }}
        />
      )}
      <LandingArrangeMenu
        add
        keepFocus
        label="Add section"
        heading="Hidden sections"
        empty="All sections are on Home"
        icon={<Plus size={14} aria-hidden />}
        count={hidden.length}
        countLabel={`${hidden.length} hidden`}
        options={hidden.map((key) => ({
          key,
          label: sectionLabel(key),
          description: sectionDescription(key),
          icon: SECTION_ICON[key],
        }))}
        onSelect={(key) =>
          onLayout(
            toggled(layout, `section:${key}`, true),
            `${sectionLabel(key as HomeSection)} shown`,
          )
        }
      />
      {canAddNumber && (
        <Button
          variant="invisible"
          size="small"
          aria-label="Add a number"
          onClick={() => setAdding(true)}
        >
          <ChartLine size={14} aria-hidden />
          <span className="landing-arrange-bar__label">Add a number</span>
        </Button>
      )}
      <Button variant="invisible" size="small" aria-label="Reset layout" onClick={onReset}>
        <RotateCcw size={14} aria-hidden />
        <span className="landing-arrange-bar__label">Reset</span>
      </Button>
      {onCancel && (
        <Button variant="invisible" size="small" onClick={onCancel}>
          Cancel
        </Button>
      )}
      <Button variant="primary" size="small" onClick={onDone}>
        <Check size={14} aria-hidden />
        Done
      </Button>
      {canAddNumber && (
        <AddTileDialog
          open={adding}
          client={numbers.client}
          full={false}
          onClose={() => setAdding(false)}
          brand={numbers.brand}
          onTrack={numbers.onTrack}
        />
      )}
    </LandingArrangeBar>
  )
}
