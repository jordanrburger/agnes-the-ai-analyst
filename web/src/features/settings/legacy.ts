import { SETTINGS_HREF } from './nav'

const LEGACY_PROFILE_ANCHORS: Record<string, string> = {
  notifications: SETTINGS_HREF.notifications,
  phone: `${SETTINGS_HREF.notifications}#phone`,
  'phone-numbers': `${SETTINGS_HREF.notifications}#phone`,
  tokens: SETTINGS_HREF.api,
  troubleshooting: `${SETTINGS_HREF.api}#troubleshooting`,
  'admin-mode': `${SETTINGS_HREF.access}#admin-mode`,
  groups: `${SETTINGS_HREF.access}#groups`,
  access: `${SETTINGS_HREF.access}#access`,
  policy: `${SETTINGS_HREF.access}#policy`,
  'sharepoint-access': `${SETTINGS_HREF.access}#sharepoint-access`,
}

export function legacyProfileTarget(hash: string): string | undefined {
  return LEGACY_PROFILE_ANCHORS[hash.replace(/^#/, '')]
}
