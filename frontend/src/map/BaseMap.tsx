import "maplibre-gl/dist/maplibre-gl.css";
import "./maplibreWorker";
import type { StyleSpecification } from "maplibre-gl";
import { type ReactNode, useEffect, useState } from "react";
import MapGL, { NavigationControl } from "react-map-gl/maplibre";
import { useOptionalMe } from "../auth/AuthGate";
import { config } from "../config";
import { outsideExtract } from "./basemap";

/** The basemap: the hosted OpenFreeMap style by default; the app's own regional PMTiles when the
 * server has them on (docs/basemap.md, D-480), falling back to the hosted style where the
 * extract ends (unless the server says "none"). Attribution comes from the style's sources. */
export function BaseMap({ children }: { children?: ReactNode }) {
  const info = useOptionalMe()?.basemap ?? null;
  const [outside, setOutside] = useState(() =>
    info
      ? outsideExtract(
          info,
          config.initialView.longitude,
          config.initialView.latitude,
          config.initialView.zoom,
        )
      : false,
  );
  // The self-hosted style is built on demand: its generator and PMTiles reader are a chunk the
  // default (hosted) setup never loads.
  const [own, setOwn] = useState<StyleSpecification | "failed" | null>(null);
  useEffect(() => {
    if (!info) return;
    let live = true;
    import("./selfHostedStyle")
      .then((m) => live && setOwn(m.selfHostedStyle(info, window.location.origin)))
      .catch(() => live && setOwn("failed"));
    return () => {
      live = false;
    };
  }, [info]);

  const ownStyle = own === "failed" ? null : own;
  const selfHosted = info !== null && own !== "failed" && !outside;
  if (selfHosted && ownStyle === null) {
    // A moment: neither style is asked for until the choice is made.
    return <div className="h-full w-full bg-slate-100" data-testid="basemap-loading" />;
  }
  return (
    <MapGL
      initialViewState={config.initialView}
      mapStyle={selfHosted && ownStyle ? ownStyle : config.basemapStyle}
      style={{ width: "100%", height: "100%" }}
      attributionControl={{ compact: true }}
      onMoveEnd={
        info
          ? (event) =>
              setOutside(
                outsideExtract(
                  info,
                  event.viewState.longitude,
                  event.viewState.latitude,
                  event.viewState.zoom,
                ),
              )
          : undefined
      }
    >
      <NavigationControl position="top-right" />
      {children}
    </MapGL>
  );
}
