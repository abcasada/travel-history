import { expect, test } from "vitest";
import { matchesPerson, personLabel } from "./label";

test("a nickname goes first, the full name after it", () => {
  expect(personLabel({ display_name: "Synthetic Gran", nickname: "Nana" })).toBe(
    "Nana (Synthetic Gran)",
  );
  expect(personLabel({ display_name: "Synthetic Gran", nickname: "" })).toBe("Synthetic Gran");
  expect(personLabel({ display_name: "Synthetic Gran" })).toBe("Synthetic Gran");
  // A nickname that is the name itself adds nothing.
  expect(personLabel({ display_name: "Nana", nickname: "nana" })).toBe("Nana");
});

test("pickers match the full name or the nickname", () => {
  const gran = { display_name: "Synthetic Gran Émilie", nickname: "Mamaw" };
  expect(matchesPerson(gran, "maw")).toBe(true);
  expect(matchesPerson(gran, "emilie")).toBe(true);
  expect(matchesPerson(gran, "  ")).toBe(true);
  expect(matchesPerson(gran, "pop")).toBe(false);
  expect(matchesPerson({ display_name: "Synthetic Pop" }, "pop")).toBe(true);
});
