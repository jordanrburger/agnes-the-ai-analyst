import { useRouteContext } from '@tanstack/react-router'

export const canOpenAccess = (user: { is_admin: boolean }): boolean => user.is_admin

export const useCanOpenAccess = (): boolean =>
  canOpenAccess(useRouteContext({ from: '__root__' }).bootstrap.user)
