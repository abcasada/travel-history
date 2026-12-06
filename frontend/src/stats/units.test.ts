import { convert, formatDistance } from "./units";

test("converts metres to miles and kilometres", () => {
  expect(convert(1609.344, "mi")).toBeCloseTo(1);
  expect(convert(2500, "km")).toBe(2.5);
});

test("formats with grouping, and a decimal for short distances", () => {
  expect(formatDistance(11_650_000, "km")).toBe("11,650 km");
  expect(formatDistance(11_650_000, "mi")).toBe("7,239 mi");
  expect(formatDistance(4_000, "km")).toBe("4.0 km");
  expect(formatDistance(0, "mi")).toBe("0.0 mi");
});
