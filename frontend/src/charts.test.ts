import { expect, it } from "vitest";
import { axisDate } from "./charts";

it("labels the time axis in the viewer's time zone, coarser for longer spans", () => {
  const t = Date.UTC(2026, 11, 31, 22, 30);
  const DAY = 86_400_000;
  expect(axisDate(t, DAY, "UTC")).toBe("22:30");
  expect(axisDate(t, DAY, "Asia/Tokyo")).toBe("07:30");
  expect(axisDate(t, 30 * DAY, "Asia/Tokyo")).toBe("Jan 1");
  expect(axisDate(t, 365 * DAY, "UTC")).toBe("Dec '26");
  expect(axisDate(t, 365 * DAY, "Asia/Tokyo")).toBe("Jan '27");
});
