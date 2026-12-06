/**
 * The home editor's pin, shared between the editor (list pane) and the map (another panel on
 * the desktop). Only in memory, never in the URL or browser storage: home locations are
 * sensitive (item 16). The editor sets it when it opens and clears it when it closes.
 */
import { create } from "zustand";
import type { LngLat } from "../map/store";

type HomePinState = {
  pin: LngLat | null;
  /** Bumped when the map should fly to the pin (a city was picked, the editor opened). */
  focus: number;
  setPin: (pin: LngLat | null, fly?: boolean) => void;
};

export const useHomePin = create<HomePinState>((set) => ({
  pin: null,
  focus: 0,
  setPin: (pin, fly = false) => set((s) => ({ pin, focus: fly ? s.focus + 1 : s.focus })),
}));
