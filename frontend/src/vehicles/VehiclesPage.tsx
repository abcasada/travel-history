/** `/vehicles`: the family's vehicles (item 23, D-240). Hidden ones show only to their managing
 * user and creator; merged duplicates are gone from the list. */
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { useListVehicles } from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { Button } from "../ui/form";
import { QueryState } from "../ui/QueryState";
import { vehicleDescription } from "./labels";
import { vehiclePaths } from "./paths";
import { RentalForm } from "./VehiclePicker";

export function VehiclesPage() {
  const me = useMe();
  const navigate = useNavigate();
  const vehicles = useListVehicles();
  const [renting, setRenting] = useState(false);
  return (
    <div className="p-4">
      <div className="mb-1 flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Vehicles</h2>
        {me.role !== "viewer" && (
          <span className="flex gap-2">
            <Link
              to={vehiclePaths.create}
              className="rounded-md bg-blue-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-800"
            >
              Add vehicle
            </Link>
            {!renting && <Button onClick={() => setRenting(true)}>Add a rental</Button>}
          </span>
        )}
      </div>
      <p className="mb-3 text-sm text-slate-600">
        Cars and other vehicles you travel in, with who owned them when. Pick one on a leg to see
        its miles in the statistics.
      </p>
      {renting && (
        <div className="mb-3">
          <RentalForm
            onCancel={() => setRenting(false)}
            onCreated={(v) => navigate(vehiclePaths.vehicle(v.id))}
          />
        </div>
      )}
      <QueryState query={vehicles} what="vehicles">
        {(rows) =>
          rows.length === 0 ? (
            <p className="text-sm text-slate-600">No vehicles yet.</p>
          ) : (
            <ul className="divide-y rounded border text-sm" aria-label="Vehicles">
              {rows.map((v) => (
                <li key={v.id} className="flex items-baseline justify-between gap-2 px-3 py-2">
                  <span>
                    <Link to={vehiclePaths.vehicle(v.id)} className="font-medium text-blue-700">
                      {v.label}
                    </Link>
                    {vehicleDescription(v) && (
                      <span className="text-slate-600"> · {vehicleDescription(v)}</span>
                    )}
                    {v.is_rental && <span className="ml-1 text-xs text-slate-500">rental</span>}
                    {v.hidden && <span className="ml-1 text-xs text-slate-500">hidden</span>}
                  </span>
                  <span className="shrink-0 text-xs text-slate-500">{v.current_owner}</span>
                </li>
              ))}
            </ul>
          )
        }
      </QueryState>
    </div>
  );
}
