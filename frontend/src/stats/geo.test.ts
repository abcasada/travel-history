import type { TerritoryShapeOut } from "../api/generated";
import { shapeFeatures, shapesBounds } from "./geo";

const SHAPES: TerritoryShapeOut[] = [
  {
    code: "US-KS",
    name: "Kansas",
    trips: 3,
    geometry: {
      type: "MultiPolygon",
      coordinates: [
        [
          [
            [-102, 37],
            [-94.6, 37],
            [-94.6, 40],
            [-102, 37],
          ],
        ],
      ],
    },
  },
  {
    code: "US-MO",
    name: "Missouri",
    trips: 1,
    geometry: {
      type: "MultiPolygon",
      coordinates: [
        [
          [
            [-94.6, 36],
            [-89, 36],
            [-89, 40.6],
            [-94.6, 36],
          ],
        ],
      ],
    },
  },
];

test("each territory becomes a feature with its trip count", () => {
  const collection = shapeFeatures(SHAPES);
  expect(collection.features).toHaveLength(2);
  expect(collection.features[0]?.properties).toEqual({ code: "US-KS", name: "Kansas", trips: 3 });
  expect(collection.features[0]?.id).toBe("US-KS");
});

test("bounds cover every outline", () => {
  expect(shapesBounds(SHAPES)).toEqual([
    [-102, 36],
    [-89, 40.6],
  ]);
  expect(shapesBounds([])).toBeNull();
});
