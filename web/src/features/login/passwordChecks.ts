import { MIN_PASSWORD_LENGTH, passwordTooShort } from '../password/policy'

export const PASSWORD_HELP = `At least ${MIN_PASSWORD_LENGTH} characters, not counting spaces at the start or end.`

export function checkNewPassword({ value }: { value: string }) {
  return passwordTooShort(value) ? 'This password is too short.' : undefined
}

export function checkConfirmation(password: () => string) {
  return ({ value }: { value: string }) =>
    value === password() ? undefined : 'The two passwords do not match.'
}
