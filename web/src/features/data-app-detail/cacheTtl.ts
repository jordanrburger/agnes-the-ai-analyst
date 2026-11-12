import type { SelectOption } from '../../patterns/FormPage'

export const FILES_CACHE_TTL_MAX_SECONDS = 86400
export const FILES_CACHE_CUSTOM = 'custom'

const PRESETS: { seconds: number; label: string }[] = [
  { seconds: 0, label: 'Off — always check for a new version' },
  { seconds: 600, label: '10 minutes' },
  { seconds: 900, label: '15 minutes' },
  { seconds: 1800, label: '30 minutes' },
  { seconds: 3600, label: '1 hour' },
  { seconds: 7200, label: '2 hours' },
]

export const FILES_CACHE_OPTIONS: SelectOption[] = [
  ...PRESETS.map((preset) => ({ value: String(preset.seconds), label: preset.label })),
  { value: FILES_CACHE_CUSTOM, label: 'Custom…' },
]

export const FILES_CACHE_UNIT_OPTIONS: SelectOption[] = [
  { value: 'minutes', label: 'minutes' },
  { value: 'seconds', label: 'seconds' },
]

export function filesCacheChoice(seconds: number): string {
  return PRESETS.some((preset) => preset.seconds === seconds) ? String(seconds) : FILES_CACHE_CUSTOM
}

export function filesCacheCustomDefaults(seconds: number): { value: number; unit: string } {
  if (seconds > 0 && seconds % 60 === 0) return { value: seconds / 60, unit: 'minutes' }
  if (seconds > 0) return { value: seconds, unit: 'seconds' }
  return { value: 15, unit: 'minutes' }
}

export function filesCacheSecondsToSave(values: Record<string, unknown>): number {
  if (values.files_cache_choice !== FILES_CACHE_CUSTOM) {
    return Number(values.files_cache_choice) || 0
  }
  const amount = Number(values.files_cache_custom_value)
  const seconds = values.files_cache_custom_unit === 'seconds' ? amount : amount * 60
  if (!Number.isFinite(seconds) || seconds < 1) {
    throw new Error('Enter a time of at least 1 second.')
  }
  if (seconds > FILES_CACHE_TTL_MAX_SECONDS) {
    throw new Error('The longest time is 24 hours (1,440 minutes or 86,400 seconds).')
  }
  return Math.round(seconds)
}
