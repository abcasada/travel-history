import { readStatsFilter, statsParams, writeStatsFilter } from "./filter";

test("reads the filter from the URL, with defaults for missing or bad values", () => {
  expect(readStatsFilter(new URLSearchParams(""))).toEqual({
    person: null,
    year: null,
    mode: "through",
    level: "country",
  });
  expect(
    readStatsFilter(new URLSearchParams("person=3&year=2019&mode=stopped&level=county")),
  ).toEqual({ person: 3, year: 2019, mode: "stopped", level: "county" });
  expect(readStatsFilter(new URLSearchParams("person=-1&year=12&mode=x&level=x"))).toEqual({
    person: null,
    year: null,
    mode: "through",
    level: "country",
  });
});

test("writes only what differs from the defaults and keeps other parameters", () => {
  const next = writeStatsFilter(new URLSearchParams("mode=stopped&other=1"), {
    person: 4,
    year: null,
    mode: "through",
    level: "region",
  });
  expect(next.toString()).toBe("other=1&person=4&level=region");
});

test("API parameters leave out an unset person and year", () => {
  expect(statsParams({ person: null, year: null, mode: "stopped", level: "county" })).toEqual({
    mode: "stopped",
  });
  expect(statsParams({ person: 2, year: 2020, mode: "through", level: "country" })).toEqual({
    person_id: 2,
    year: 2020,
    mode: "through",
  });
});
