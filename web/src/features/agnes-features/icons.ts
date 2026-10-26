import {
  BadgeCheckIcon,
  BookOpenIcon,
  BotIcon,
  Building2Icon,
  DatabaseIcon,
  FileTextIcon,
  LayoutDashboardIcon,
  MessageSquareIcon,
  PlugIcon,
  PuzzleIcon,
  RocketIcon,
  ShieldCheckIcon,
  SigmaIcon,
  SparklesIcon,
  WalletIcon,
} from '@keboola/design/icons'
import type { ComponentType } from 'react'

export type FeatureIcon = ComponentType<{ className?: string; 'aria-hidden'?: boolean }>

const BY_SLUG: Record<string, FeatureIcon> = {
  'ask-agnes': MessageSquareIcon,
  'company-data': DatabaseIcon,
  metrics: SigmaIcon,
  'company-knowledge': BookOpenIcon,
  agents: BotIcon,
  artifacts: FileTextIcon,
  'data-apps': LayoutDashboardIcon,
  'skills-and-plugins': PuzzleIcon,
  'your-tools': PlugIcon,
  governance: ShieldCheckIcon,
  'agent-wallet': WalletIcon,
  'getting-started': RocketIcon,
  documentation: BookOpenIcon,
}

const TRUST: FeatureIcon[] = [ShieldCheckIcon, BadgeCheckIcon, Building2Icon]

export function iconForHref(href: string | null | undefined): FeatureIcon {
  const slug = (href ?? '').split(/[?#]/)[0]?.split('/').filter(Boolean).pop() ?? ''
  return BY_SLUG[slug] ?? SparklesIcon
}

export function trustIcon(index: number): FeatureIcon {
  return TRUST[index % TRUST.length] ?? ShieldCheckIcon
}
