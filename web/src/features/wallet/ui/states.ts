export type PaymentState = 'reserved' | 'signed' | 'settled' | 'released' | 'refused'
export type DeliveryOutcome = 'response_received' | 'merchant_error' | 'no_response' | 'not_sent'
export type MerchantStatus = 'observed' | 'promoted' | 'blocked'

export const PAYMENT_STATE_TEXT: Record<PaymentState, string> = {
  reserved: 'Reserved',
  signed: 'Signed, not settled',
  settled: 'Settled',
  released: 'Released, nothing paid',
  refused: 'Refused',
}

export const DELIVERY_OUTCOME_TEXT: Record<DeliveryOutcome, string> = {
  response_received: 'Response received',
  merchant_error: 'Merchant error',
  no_response: 'No response',
  not_sent: 'Not sent',
}

export const MERCHANT_STATUS_TEXT: Record<MerchantStatus, string> = {
  observed: 'Standard limits',
  promoted: 'Custom limits',
  blocked: 'Blocked',
}

export function stateText(map: Readonly<Record<string, string>>, value: string): string {
  return map[value] ?? value
}
