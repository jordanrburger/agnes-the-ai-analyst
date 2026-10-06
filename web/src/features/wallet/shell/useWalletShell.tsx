import type { ReactNode } from 'react'
import { ToastStack, useToasts } from '../../../components/Toaster'
import type { PageHeaderProps, QueryLike } from '../../../patterns'
import type { WalletOverview } from '../api/overview'
import { walletHeader } from './header'
import type { WalletSection } from './nav'
import type { Toast } from './toast'
import { useWalletOverview } from './useWalletOverview'
import { WalletBanners } from './WalletBanners'
import { WalletHeaderActions } from './WalletHeaderActions'
import { WalletNav } from './WalletNav'

export interface WalletShell {
  overview: QueryLike<WalletOverview>
  header: PageHeaderProps
  tabs: ReactNode
  notice: ReactNode
  toast: Toast
  toasts: ReactNode
}

export function useWalletShell(section: WalletSection): WalletShell {
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()
  return {
    overview,
    header: walletHeader(
      section,
      overview.data,
      overview.data?.can_control ? <WalletHeaderActions overview={overview.data} /> : undefined,
    ),
    tabs: <WalletNav current={section} />,
    notice: <WalletBanners overview={overview.data} />,
    toast,
    toasts: <ToastStack toasts={toasts} />,
  }
}
