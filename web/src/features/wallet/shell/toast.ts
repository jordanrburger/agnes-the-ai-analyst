import type { ToastKind } from '../../../patterns/toast'

export type Toast = (text: string, kind?: ToastKind) => void
