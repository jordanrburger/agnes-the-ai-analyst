import { AppLink, StateView } from '../../patterns'

export const NEEDS_CHAT = 'Building a new number needs chat. Ask your admin for access.'

const nothingToPickMessage = (brand: string, canAsk: boolean) =>
  canAsk
    ? `Tell ${brand} what you want to follow, like weekly sales or open support tickets, and it sets up a number you can pin here.`
    : `Nothing to pin yet. ${NEEDS_CHAT}`

export function NoNumbersYet({ brand, canAsk }: { brand: string; canAsk: boolean }) {
  return (
    <StateView
      state="empty"
      message={nothingToPickMessage(brand, canAsk)}
      action={
        <AppLink href="/documentation/home#pinning-a-number">How numbers on Home work</AppLink>
      }
    />
  )
}
