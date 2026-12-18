import test from 'node:test';
import assert from 'node:assert/strict';
import { histogram, median, formatTokens, formatMinutes } from '../src/admin/monitorDistribution.js';

function distribution(values) {
  return histogram(values, median(values), String);
}

test('cuts follow the median, include lower bounds and keep outliers in the tails', () => {
  for (const scale of [1, 1000, 100000]) {
    const values = [160, 0, 100, 40, 80, 120, 999999].map(n => n * scale);
    const bars = distribution(values);
    assert.deepEqual(bars.map(b => b.count), [1, 1, 2, 1, 2]);
    assert.equal(bars[2].label, 80 * scale + ' 至未滿 ' + 120 * scale);
  }
});

test('use the same width on both sides of a two-minute median', () => {
  const bars = distribution([120000]);
  assert.equal(bars[2].label, '96000 至未滿 144000');
  assert.equal(bars[3].label, '144000 至未滿 192000');
});

test('empty, single, identical and small samples', () => {
  assert.deepEqual(distribution([]), []);
  for (const value of [0, 1, 2, 3, 4, 5, 12345]) {
    for (const values of [[value], [value, value, value]]) {
      assert.deepEqual(distribution(values).map(b => b.count), [0, 0, values.length, 0, 0]);
    }
  }
});

test('even samples use the midpoint, which need not be an observed value', () => {
  assert.equal(median([101, 100]), 100.5);
  assert.deepEqual(distribution([0, 201]).map(b => b.count), [1, 0, 0, 0, 1]);
  assert.deepEqual(distribution([0, 1]).map(b => b.count), [0, 0, 1, 1, 0]);
});

test('overview medians and all five bands use 萬 and 分 without changing counts', () => {
  for (const [format, scale, unit] of [[formatTokens, 10000, '萬'], [formatMinutes, 60000, '分']]) {
    assert.equal(format(null), '—');
    assert.equal(format(0), '0 ' + unit);
    assert.equal(format(2.54 * scale), '2.5 ' + unit);
    const values = [0, 1, 2.5, 3, 4].map(v => v * scale);
    const bars = histogram(values, median(values), format);
    assert.deepEqual(bars.map(b => b.count), [1, 1, 1, 1, 1]);
    assert.deepEqual(bars.map(b => b.label), [
      '未滿 1 ' + unit, '1 ' + unit + ' 至未滿 2 ' + unit,
      '2 ' + unit + ' 至未滿 3 ' + unit, '3 ' + unit + ' 至未滿 4 ' + unit, '4 ' + unit + ' 以上'
    ]);
    const tiny = histogram([10], 10, format);
    assert.notEqual(format(4), format(8));
    assert.equal(tiny[1].label, format(4) + ' 至未滿 ' + format(8));
  }
  assert.equal(formatTokens(125000), '12.5 萬');
  assert.equal(formatMinutes(150000), '2.5 分');
  assert.equal(formatMinutes(30000), '0.5 分');
});
