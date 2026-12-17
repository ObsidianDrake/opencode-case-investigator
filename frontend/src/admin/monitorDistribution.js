export function median(samples) {
  if (!samples.length) return null;
  samples.sort((a, b) => a - b);
  const mid = Math.floor(samples.length / 2);
  return samples.length % 2 ? samples[mid] : (samples[mid - 1] + samples[mid]) / 2;
}

// Divide zero to twice the median into five bands. Round the width only once
// before counting, so a sample exactly on a cut always enters the next band.
export function histogram(values, center, format) {
  if (!values.length) return [];
  const width = Number((center * 2 / 5).toPrecision(2));
  const cut = i => Math.round(width * i);
  const low = Math.min(Math.floor(center), Math.max(2, cut(2)));
  const high = Math.max(Math.floor(center) + 1, cut(3));
  const bounds = [0, Math.max(0, Math.min(low - 1, cut(1))), low, high, Math.max(high + 1, cut(4)), Infinity];
  const bars = bounds.slice(1).map((end, key) => {
    const start = bounds[key];
    // With a median below two, there aren't two distinct nonnegative
    // integer values below it. Leave the impossible bands empty.
    const label = start === end ? '—' : end === Infinity ? format(start) + ' 以上'
      : start === 0 ? '未滿 ' + format(end) : format(start) + ' 至未滿 ' + format(end);
    return { key, label, count: 0 };
  });
  for (const value of values) {
    const index = bounds.findIndex(limit => value < limit) - 1;
    bars[index].count++;
  }
  return bars;
}
