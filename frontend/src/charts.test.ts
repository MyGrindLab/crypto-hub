import { expect, it } from "vitest";
import { axisDate, shortUsd, thin } from "./charts";

it("labels the time axis in the viewer's time zone, coarser for longer spans", () => {
  const t = Date.UTC(2026, 11, 31, 22, 30);
  const DAY = 86_400_000;
  expect(axisDate(t, DAY, "UTC")).toBe("22:30");
  expect(axisDate(t, DAY, "Asia/Tokyo")).toBe("07:30");
  expect(axisDate(t, 30 * DAY, "Asia/Tokyo")).toBe("Jan 1");
  expect(axisDate(t, 365 * DAY, "UTC")).toBe("Dec '26");
  expect(axisDate(t, 365 * DAY, "Asia/Tokyo")).toBe("Jan '27");
});

it("thins a long series but keeps its ends, peak and dip, in order", () => {
  const points = Array.from({ length: 5000 }, (_, x) => ({ x, y: x === 1234 ? 99 : x === 4321 ? -99 : Math.sin(x) }));
  const t = thin(points, 300);
  expect(t.length).toBeLessThanOrEqual(300);
  expect([t[0], t[t.length - 1]]).toEqual([points[0], points[4999]]);
  expect(t).toContain(points[1234]);
  expect(t).toContain(points[4321]);
  expect(t.every((p, i) => i === 0 || p.x > t[i - 1].x)).toBe(true);
  expect(thin(points, 5000)).toBe(points);
});

it("shortens axis money only from a thousand up", () => {
  expect(shortUsd(64000)).toBe("$64K");
  expect(shortUsd(97250)).toBe("$97.25K");
  expect(shortUsd(1_200_000)).toBe("$1.2M");
  expect(shortUsd(250)).toBe("$250");
  expect(shortUsd(0.000012)).toBe("$0.000012");
});
