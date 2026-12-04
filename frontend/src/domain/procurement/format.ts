export const NOT_AVAILABLE = '—';

export function formatNumber(value: number | null | undefined): string {
  return value === null || value === undefined ? NOT_AVAILABLE : value.toLocaleString('en-IN');
}

export function formatMoney(value: number | null | undefined, currencyCode: string | null | undefined): string {
  if (value === null || value === undefined) return NOT_AVAILABLE;
  const amount = value.toLocaleString('en-IN', { maximumFractionDigits: 2 });
  return currencyCode === 'INR' ? `₹${amount}` : `${currencyCode ?? ''} ${amount}`.trim();
}

export function formatInr(value: number | null | undefined): string {
  return formatMoney(value, 'INR');
}

export function formatStatus(status: string | null | undefined): string {
  return status ? status.replace(/_/g, ' ').toUpperCase() : NOT_AVAILABLE;
}
