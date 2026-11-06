import { AppLink, StateView } from '../../patterns'

const noNumbersMessage = (brand: string, canAsk: boolean) =>
  `Numbers come from artifacts with live data, and none you can open has it yet. ${
    canAsk ? `Ask ${brand} to build one above, or ask` : 'Ask'
  } an artifact’s owner or editor to turn on live data in its Data panel.`

export const NEEDS_CHAT = 'Building a new number needs chat. Ask your admin for access.'

const nothingToPickMessage = (brand: string, canAsk: boolean) =>
  canAsk
    ? `Tell ${brand} what you want to follow, like weekly sales or open support tickets, and it sets up a number you can pin here.`
    : `Nothing to pin yet. ${NEEDS_CHAT}`

export function NoNumbersYet({
  guided,
  brand,
  canAsk,
}: {
  guided: boolean
  brand: string
  canAsk: boolean
}) {
  if (guided)
    return (
      <StateView
        state="empty"
        message={nothingToPickMessage(brand, canAsk)}
        action={
          <AppLink href="/documentation/home#pinning-a-number">How numbers on Home work</AppLink>
        }
      />
    )
  return (
    <StateView
      state="empty"
      title="No numbers to pin yet"
      message={noNumbersMessage(brand, canAsk)}
      action={<AppLink href="/documentation/artifacts#live-data">How live data works</AppLink>}
    />
  )
}
