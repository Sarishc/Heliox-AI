import assert from "node:assert/strict";
import test from "node:test";
import { OTHER, expectedThisMonth, lastDays, seriesOf, timelineOf, unusualDays, usdShort, weeksOf } from "../lib/overview.ts";

const row = (date, gpu_type, cost_usd) => ({ date, gpu_type, cost_usd });
const ahead = (date, value) => ({ date, value, lower_bound: value - 1, upper_bound: value + 1 });

test("days after the last bill are not drawn as zero, days without spend before it are", () => {
  const rows = [row("2026-03-01", "h100", 10), row("2026-03-03", "h100", 30), row("2026-03-03", "l4", 5)];
  const days = timelineOf(rows, seriesOf(rows), "2026-03-01", "2026-03-06");
  assert.deepEqual(days.map((d) => [d.date, d.total]), [["2026-03-01", 10], ["2026-03-02", 0], ["2026-03-03", 35]]);
});

test("a day that is still being billed shows its forecast instead", () => {
  const rows = [row("2026-03-01", "h100", 10), row("2026-03-02", "h100", 1)];
  const days = timelineOf(rows, seriesOf(rows), "2026-03-01", "2026-03-02", [ahead("2026-03-02", 11), ahead("2026-03-03", 12)]);
  assert.deepEqual(days.map((d) => [d.date, d.total, d.forecast]), [
    ["2026-03-01", 10, null],
    ["2026-03-02", 0, 11],
    ["2026-03-03", 0, 12],
  ]);
});

test("small GPU types are grouped, and nothing is lost from the total", () => {
  const rows = ["h100", "a100", "l4", "t4", "v100", "k80", "p4"].map((gpu, i) => row("2026-03-01", gpu, 100 - i));
  const series = seriesOf(rows);
  assert.equal(series.length, 5);
  assert.equal(series.at(-1).key, OTHER);
  const total = rows.reduce((sum, r) => sum + r.cost_usd, 0);
  assert.equal(series.reduce((sum, s) => sum + s.total, 0), total);
  const [day] = timelineOf(rows, series, "2026-03-01", "2026-03-01");
  assert.equal(day.total, total);
  assert.equal(Object.values(day.costs).reduce((a, b) => a + b, 0), total);
});

test("a GPU keeps its colour when others leave the chart, and no two share one", () => {
  const all = seriesOf([row("2026-03-01", "v100", 9), row("2026-03-01", "a100", 5), row("2026-03-01", "h100", 3)]);
  const one = seriesOf([row("2026-03-01", "a100", 5)]);
  assert.equal(all.find((s) => s.key === "a100").color, one[0].color);
  assert.equal(new Set(all.map((s) => s.color)).size, 3);
});

test("the month is its finished days plus the forecast for the rest", () => {
  const historical = [ahead("2026-02-28", 99), ahead("2026-03-01", 10), ahead("2026-03-02", 20)];
  const rest = Array.from({ length: 29 }, (_, i) => ahead(`2026-03-${String(i + 3).padStart(2, "0")}`, 10));
  assert.equal(expectedThisMonth({ historical, forecast: [...rest, ahead("2026-04-01", 50)] }, "2026-03-03"), 30 + 290);
  assert.equal(expectedThisMonth({ historical, forecast: rest.slice(0, 5) }, "2026-03-03"), null);
  assert.equal(expectedThisMonth(null, "2026-03-03"), null);
});

test("a preset covers exactly its number of UTC days", () => {
  assert.deepEqual(lastDays(1, new Date("2026-03-01T23:30:00-08:00")), { start: "2026-03-02", end: "2026-03-02" });
  assert.deepEqual(lastDays(30, new Date("2026-03-30T12:00:00Z")), { start: "2026-03-01", end: "2026-03-30" });
});

test("axis labels stay distinct", () => {
  assert.deepEqual([800, 1600, 2400, 1_200_000].map(usdShort), ["$800", "$1.6k", "$2.4k", "$1.2M"]);
});

test("only days far above the usual are marked, and never the forecast", () => {
  const day = (n, total, forecast = null) => ({ date: `2026-03-${String(n).padStart(2, "0")}`, total, costs: {}, forecast, range: null });
  const steady = [1, 2, 3, 4, 5, 6, 7].map((n) => day(n, 100));
  assert.deepEqual([...unusualDays(steady)], []);
  assert.deepEqual([...unusualDays([...steady, day(8, 160), day(9, 0, 900)])], ["2026-03-08"]);
  assert.deepEqual([...unusualDays([day(1, 100), day(2, 900)])], []); // too few days to know what is usual
});

test("a calendar month starts on the right weekday and holds each day once", () => {
  const march = weeksOf("2026-03"); // the 1st is a Sunday
  assert.deepEqual(march[0], [null, null, null, null, null, null, "2026-03-01"]);
  assert.equal(march.flat().filter(Boolean).length, 31);
  assert.ok(march.every((week) => week.length === 7));
  assert.equal(weeksOf("2028-02").flat().filter(Boolean).length, 29);
  assert.equal(weeksOf("2026-02").length, 5); // the 1st is a Sunday: 6 blanks and 28 days
});
