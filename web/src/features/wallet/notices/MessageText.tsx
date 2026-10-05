import { Fragment } from 'react'
import { Address, CopyButton, shortAddress } from '../ui'

const HEX = /(0x[0-9a-fA-F]{64}|0x[0-9a-fA-F]{40})(?![0-9a-fA-F])/

export function MessageText({ text, network }: { text: string; network?: string | null }) {
  const parts = text.split(HEX)
  return (
    <span>
      {parts.map((part, i) => {
        if (i % 2 === 0) return <Fragment key={i}>{part}</Fragment>
        if (part.length === 42) return <Address key={i} value={part} network={network} />
        return (
          <span key={i} className="tw:inline-flex tw:items-center tw:gap-2">
            <code title={part}>{shortAddress(part)}</code>
            <CopyButton value={part} label="Copy transaction hash" text="Copy" />
          </span>
        )
      })}
    </span>
  )
}
