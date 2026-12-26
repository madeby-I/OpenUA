// What a copilot question costs, from the token counts the log keeps (no USD column in D1).

// USD per million tokens: input, output, cache read, cache write.
export const PRICES = {
  'claude-opus-5-5': [4, 20, 0.2, 5],
  'claude-opus-5': [5, 25, 0.5, 6.25],
};

/** The price list for a model; an unknown model is priced like the dearest one (a safe overestimate). */
export function priceFor(model) {
  if (PRICES[model]) return PRICES[model];
  return Object.values(PRICES).reduce((a, b) => (b[1] > a[1] ? b : a));
}

/** USD for one logged row, or null for a model without a known price (the dashboard shows "—"). */
export function costUsd(row) {
  const price = PRICES[row.model];
  if (!price) return null;
  const [inp, out, read, write] = price;
  return ((row.input_tokens || 0) * inp + (row.output_tokens || 0) * out + (row.cache_read || 0) * read + (row.cache_write || 0) * write) / 1e6;
}
