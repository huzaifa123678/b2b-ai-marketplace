/**
 * Format exact decimal PKR strings from the backend without floating-point arithmetic.
 */
export function formatPkr(value: string | number): string {
  const raw = String(value).trim();
  const [intPartRaw, fracPartRaw] = raw.split(".");
  const isNegative = intPartRaw.startsWith("-");
  const digits = isNegative ? intPartRaw.slice(1) : intPartRaw;
  const formattedInt = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const sign = isNegative ? "-" : "";

  if (!fracPartRaw || /^0+$/.test(fracPartRaw)) {
    return `Rs. ${sign}${formattedInt}`;
  }
  const paddedFrac = fracPartRaw.slice(0, 2).padEnd(2, "0");
  return `Rs. ${sign}${formattedInt}.${paddedFrac}`;
}
