export const DEFAULT_LEVELS = 3
export const MIN_LEVELS = 2
export const MAX_LEVELS = 5

export function clampLevels(value: number): number {
  return Number.isFinite(value)
    ? Math.min(MAX_LEVELS, Math.max(MIN_LEVELS, Math.round(value)))
    : DEFAULT_LEVELS
}
