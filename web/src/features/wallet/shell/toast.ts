import type { ToastKind } from '../../../components/Toaster'

export type Toast = (text: string, kind?: ToastKind) => void
