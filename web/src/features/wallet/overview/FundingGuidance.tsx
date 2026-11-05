import { AppLink } from '../../../patterns/AppLink'
import qrcode from 'qrcode-generator'
import { useMemo } from 'react'
import type { WalletOverview } from '../api/overview'
import { networkLabel, txExplorerUrl } from '../shell/network'
import { Address, money, utcText } from '../ui'

export type FundingGuidanceProps = Pick<
  WalletOverview,
  'network' | 'funds' | 'asset' | 'address' | 'last_deposit' | 'low_balance_threshold_usd'
>

function fundsWarning(funds: WalletOverview['funds'], network: string, asset: string): string {
  if (funds === 'real')
    return `Real funds: send only ${asset} on ${network}. Anything sent on another network or as another token is lost.`
  return `Test funds: ${network} is a test network. Send only test ${asset}; it has no real value.`
}

function LastDeposit({
  deposit,
  network,
}: {
  deposit: WalletOverview['last_deposit']
  network: string
}) {
  if (!deposit) return <span>No deposit recorded yet</span>
  const at = utcText(deposit.at)
  const href = deposit.tx_hash ? txExplorerUrl(network, deposit.tx_hash) : null
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
      <span>{money(deposit.amount_usd)}</span>
      <span>{at ? `on ${at}` : 'at an unknown time'}</span>
      {href && (
        <AppLink href={href} target="_blank" rel="noopener noreferrer">
          View deposit on explorer
        </AppLink>
      )}
    </span>
  )
}

const QR_MARGIN = 4
export const QR_DARK = '#000000'
export const QR_LIGHT = '#ffffff'

function qrPath(address: string): { d: string; size: number } {
  const code = qrcode(0, 'M')
  code.addData(address)
  code.make()
  const count = code.getModuleCount()
  const cells: string[] = []
  for (let row = 0; row < count; row++)
    for (let col = 0; col < count; col++)
      if (code.isDark(row, col)) cells.push(`M${col + QR_MARGIN} ${row + QR_MARGIN}h1v1h-1z`)
  return { d: cells.join(''), size: count + QR_MARGIN * 2 }
}

function AddressQr({
  address,
  asset,
  network,
}: {
  address: string
  asset: string
  network: string
}) {
  const { d, size } = useMemo(() => qrPath(address), [address])
  return (
    <figure
      aria-label="Scan to fund"
      className="tw:m-0 tw:flex tw:flex-col tw:items-start tw:gap-1"
    >
      <svg
        role="img"
        aria-label={`QR code of the wallet address ${address}`}
        viewBox={`0 0 ${size} ${size}`}
        width={160}
        height={160}
        shapeRendering="crispEdges"
      >
        <rect width={size} height={size} fill={QR_LIGHT} />
        <path d={d} fill={QR_DARK} />
      </svg>
      <figcaption>
        <strong>{`Only send ${asset} on ${network}`}</strong>
        <span className="tw:block" style={{ color: 'var(--ds-text-secondary)' }}>
          The code holds the wallet address only, with no amount or network.
        </span>
      </figcaption>
    </figure>
  )
}

export function FundingGuidance({
  network,
  funds,
  asset,
  address,
  last_deposit,
  low_balance_threshold_usd,
}: FundingGuidanceProps) {
  const label = networkLabel(network)
  return (
    <section aria-label="Fund the wallet" className="tw:flex tw:flex-col tw:gap-2">
      <strong>{`Send ${asset} on ${label}`}</strong>
      <dl className="tw:m-0 tw:grid tw:grid-cols-[auto_1fr] tw:gap-x-4 tw:gap-y-1">
        <dt>Wallet address</dt>
        <dd className="tw:m-0">
          <Address value={address} network={network} />
        </dd>
        <dt>Last deposit</dt>
        <dd className="tw:m-0">
          <LastDeposit deposit={last_deposit} network={network} />
        </dd>
        <dt>Low-balance warning</dt>
        <dd className="tw:m-0">
          {low_balance_threshold_usd
            ? `Warns when the balance on chain falls below ${money(low_balance_threshold_usd)}`
            : 'No low-balance warning is set'}
        </dd>
      </dl>
      <AddressQr address={address} asset={asset} network={label} />
      <p
        role="note"
        className="tw:m-0"
        style={{ color: funds === 'real' ? 'var(--ds-warn-ink)' : 'var(--ds-text-secondary)' }}
      >
        {fundsWarning(funds, label, asset)}
      </p>
    </section>
  )
}
