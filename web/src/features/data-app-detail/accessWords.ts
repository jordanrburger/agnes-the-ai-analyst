import { SHARING_LABEL } from '../../patterns/sharing'

export interface AccessData {
  dataIdentity: string | null | undefined
  isOwner: boolean
  ownerName: string
  serviceAccountName?: string | null
  serviceAccountActive?: boolean | null
}

export function whoCanOpen(visibility: string): string {
  if (visibility === 'workspace') return SHARING_LABEL.everyone
  if (visibility === 'shared') return SHARING_LABEL.groups
  return SHARING_LABEL.private
}

export function ownerNameOf(app: {
  owner_name?: string | null
  owner_email?: string | null
}): string {
  return app.owner_name?.trim() || app.owner_email?.split('@')[0] || 'the owner'
}

function accountName(app: AccessData): string {
  return app.serviceAccountName || 'a service account'
}

export function readsAs(app: AccessData): string {
  if (app.dataIdentity === 'viewer') return 'Reads as each person'
  if (app.dataIdentity === 'service_account')
    return app.serviceAccountActive === false
      ? `Can't read data, ${accountName(app)} is deactivated`
      : `Reads as ${accountName(app)}`
  return app.isOwner ? 'Reads as you' : `Reads as ${app.ownerName}`
}

export function whatYouSee(app: AccessData): string {
  if (app.dataIdentity === 'viewer') return 'You see your own data'
  if (app.dataIdentity === 'service_account')
    return app.serviceAccountActive === false
      ? "Can't read data right now"
      : 'You see shared read-only data'
  return app.isOwner ? 'You see your own data' : `You see ${app.ownerName}'s data`
}

export const CAN_SEE = 'Can see'
