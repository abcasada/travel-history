/** Every map label sets a font the basemap's glyph server has: without "text-font", MapLibre
 * asks for its default stack (Open Sans / Arial Unicode MS), which OpenFreeMap answers with 404.
 * A source scan, so a new label layer anywhere is covered. */
const sources = import.meta.glob("../**/*.tsx", { query: "?raw", import: "default", eager: true });

test("every layout with a text-field also sets text-font", () => {
  const missing: string[] = [];
  for (const [file, text] of Object.entries(sources) as [string, string][]) {
    if (file.includes(".test.")) continue;
    let at = text.indexOf('"text-field"');
    while (at !== -1) {
      const start = text.lastIndexOf("layout", at);
      const end = text.indexOf("}}", at);
      if (!text.slice(start, end).includes('"text-font"')) missing.push(`${file}:${at}`);
      at = text.indexOf('"text-field"', at + 1);
    }
  }
  expect(Object.keys(sources).length).toBeGreaterThan(10);
  expect(missing).toEqual([]);
});
