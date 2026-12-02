import type { components } from '../../../api/schema'
import { formatMoney } from '../../../patterns/numberFormat'

export type AgentFlag = components['schemas']['FlagOut']
type FlagAmount = components['schemas']['FlagAmount']

export const BLOCKS_CLOSE_WORD = 'Blocks the close'

export function flagDocuments(flag: AgentFlag): string[] {
  if (flag.documents?.length) return flag.documents
  return flag.document_number ? [flag.document_number] : []
}

export function amountText(amount: FlagAmount): string {
  const whole = Number.isInteger(amount.value)
  return formatMoney(amount.value, amount.currency, {
    digits: whole ? 0 : 2,
    minDigits: whole ? 0 : 2,
    signed: true,
    narrow: true,
  })
}

export function amountsLine(flag: AgentFlag): string | null {
  const amounts = flag.amounts ?? []
  return amounts.length ? amounts.map(amountText).join(' / ') : null
}

export function thingLine(flag: AgentFlag): string | null {
  const [first, ...rest] = flagDocuments(flag)
  const parts: string[] = []
  if (first) parts.push(rest.length ? `${first} +${rest.length}` : first)
  if (flag.check) parts.push(flag.check)
  return parts.length ? parts.join(' · ') : null
}

export function reportName(flag: AgentFlag): string | null {
  return flag.report_label ?? flag.report ?? null
}

export function flagAction(flag: AgentFlag): { label: string; href: string } | null {
  const href = flag.action?.link ?? flag.link
  if (flag.action && href) return { label: flag.action.label, href }
  if (flag.link) return { label: 'Open the page', href: flag.link }
  return null
}
