interface Tour {
  autoLaunchTour: (id: string) => unknown
  dismissActiveTour: () => unknown
}

interface BrowserNotify {
  enableBrowserNotifications: () => Promise<unknown>
  isBrowserNotifyEnabled: () => unknown
}

const isObject = (value: unknown): value is object => typeof value === 'object' && value !== null

const isTour = (value: unknown): value is Tour =>
  isObject(value) &&
  'autoLaunchTour' in value &&
  typeof value.autoLaunchTour === 'function' &&
  'dismissActiveTour' in value &&
  typeof value.dismissActiveTour === 'function'

const isBrowserNotify = (value: unknown): value is BrowserNotify =>
  isObject(value) &&
  'enableBrowserNotifications' in value &&
  typeof value.enableBrowserNotifications === 'function' &&
  'isBrowserNotifyEnabled' in value &&
  typeof value.isBrowserNotifyEnabled === 'function'

const shellValue = (name: string): unknown => Reflect.get(window, name)

const shellText = (name: string) => {
  const value = shellValue(name)
  return typeof value === 'string' ? value.trim() : ''
}

export const WELCOME_TOUR = 'welcome'

export const onboardingEnabled = () => shellValue('_agOnboardingEnabled') !== false

export const connectPageOn = () => shellValue('_agConnectPage') === true

export const telegramBot = () => shellText('_agTelegramBot')

export const loadTour = async (): Promise<Tour | null> => {
  const url = shellText('_agTourUrl') || '/static/js/tour.js'
  try {
    const mod: unknown = await import(/* @vite-ignore */ url)
    return isTour(mod) ? mod : null
  } catch {
    return null
  }
}

export const launchTourAt = async (id: string, step?: string): Promise<boolean> => {
  const tour: unknown = await loadTour()
  if (!isObject(tour) || !('launchTour' in tour) || typeof tour.launchTour !== 'function') {
    return false
  }
  const indexOf = 'tourIndexOf' in tour ? tour.tourIndexOf : null
  const index: unknown = step && typeof indexOf === 'function' ? indexOf(id, step) : 0
  tour.launchTour(id, typeof index === 'number' ? index : 0)
  return true
}

let tourDismissed = false

export const tourWasDismissed = () => tourDismissed

export const dismissTourIfShowing = () => {
  tourDismissed = true
  if (!document.querySelector('.tour-overlay')) return
  void loadTour().then((tour) => tour?.dismissActiveTour())
}

const browserNotify = (): BrowserNotify | null => {
  const value = shellValue('agnesSessionStatus')
  return isBrowserNotify(value) ? value : null
}

export const browserNotifyOfferable = () => {
  const notify = browserNotify()
  if (!notify || !('Notification' in window)) return false
  if (window.Notification.permission === 'denied') return false
  return notify.isBrowserNotifyEnabled() !== true
}

export const enableBrowserNotify = async (): Promise<boolean> => {
  const notify = browserNotify()
  if (!notify) return false
  try {
    return (await notify.enableBrowserNotifications()) === 'granted'
  } catch {
    return false
  }
}
