import { mapSize, mobileTab } from "./mobileTabs";

test.each([
  ["/", "map"],
  ["/trips", "trips"],
  ["/trips/new", "trips"],
  ["/trips/12/edit", "trips"],
  ["/trips/12/legs/3/route", "trips"],
  ["/history", "history"],
  ["/history/bakeoff", "history"],
  ["/me", "me"],
  ["/tags", "me"],
  ["/purposes", "me"],
  ["/people", "me"],
  ["/flights", "me"],
  ["/homes", "me"],
  ["/homes/new", "me"],
  ["/homes/4/edit", "me"],
  ["/imports", "me"],
  ["/imports/4", "me"],
  ["/trackers", "me"],
  ["/about", "me"],
  ["/review", "history"],
  ["/vehicles", null],
  ["/stats", "me"],
  ["/tripsx", null],
  ["/nowhere", null],
])("%s belongs to the %s tab", (pathname, tab) => {
  expect(mobileTab(pathname)).toBe(tab);
});

test.each([
  ["/", "large"],
  ["/trips", "half"],
  ["/trips/12", "half"],
  ["/history", "half"],
  ["/imports/4", "half"],
  ["/stats", "half"],
  ["/homes", "half"],
  ["/homes/4/edit", "half"],
  ["/review", "none"],
  ["/imports", "none"],
  ["/me", "none"],
  ["/tags", "none"],
  ["/flights", "none"],
])("%s gives the map %s", (pathname, size) => {
  expect(mapSize(pathname)).toBe(size);
});
