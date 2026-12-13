import { describe, expect, test } from "vitest";
import { detectFileKind, detectFlightKind, headerCells } from "./flightKinds";

const MFR24 =
  "Date,Flight number,From,To,Dep time,Arr time,Duration,Airline,Aircraft,Registration,Seat number,Seat type,Flight class,Flight reason,Note";
const FLIGHTY =
  "Date,Airline,Flight,From,To,Canceled,Diverted To,Gate Departure (Scheduled),Take off (Actual),Aircraft Type Name,Seat,Cabin Class,Notes";
const TEMPLATE =
  "trip_key,date,dep_time,arr_time,arr_date,from,to,airline,flight_number,cabin_class";

describe("detectFlightKind", () => {
  test("recognises each format by its header row", () => {
    expect(detectFlightKind(headerCells(MFR24))).toBe("myflightradar24");
    expect(detectFlightKind(headerCells(FLIGHTY))).toBe("flighty");
    expect(detectFlightKind(headerCells(TEMPLATE))).toBe("flights_template");
  });

  test("ignores case, punctuation and column order", () => {
    expect(detectFlightKind(["TO", "FROM", "DATE", "Flight-Class"])).toBe("myflightradar24");
    expect(detectFlightKind(["to", "from", "Take-off (Actual)"])).toBe("flighty");
  });

  test("returns null for a file that is none of them", () => {
    expect(detectFlightKind(["Date", "Origin", "Destination"])).toBeNull();
    expect(detectFlightKind([])).toBeNull();
  });
});

describe("headerCells", () => {
  test("drops a byte-order mark and reads quoted cells", () => {
    expect(headerCells('﻿Date,"Flight, number","Say ""hi"""\nrest,of,file')).toEqual([
      "Date",
      "Flight, number",
      'Say "hi"',
    ]);
  });
});

test("detectFileKind reads the start of a file", async () => {
  const file = new File([`${FLIGHTY}\n2023-05-14,UAL,1234,MCI,DEN,false,,,,,,,SYNTHETIC`], "x.csv");
  expect(await detectFileKind(file)).toBe("flighty");
  expect(await detectFileKind(new File(["a,b\n1,2"], "y.csv"))).toBeNull();
});
