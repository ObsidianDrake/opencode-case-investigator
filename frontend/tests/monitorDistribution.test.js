import test from 'node:test';
import assert from 'node:assert/strict';
import { histogram, median } from '../src/admin/monitorDistribution.js';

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
