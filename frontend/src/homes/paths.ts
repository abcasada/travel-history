/** URL builders for the home-history pages (item 16). Only ids go into these URLs: home
 * locations are sensitive, so no coordinates, addresses or dates are ever put in a link. */
import { matchPath } from "react-router";

export const homePaths = {
  list: "/homes",
  create: "/homes/new",
  edit: (periodId: number) => `/homes/${periodId}/edit`,
  /** The list for one person (`?person=` is that person's id). */
  forPerson: (personId: number | null) =>
    personId === null ? "/homes" : `/homes?person=${personId}`,
};

export function underHomes(pathname: string): boolean {
  return pathname === homePaths.list || pathname.startsWith(`${homePaths.list}/`);
}

/** The period whose editor is open (`/homes/12/edit`), else null. */
export function editedHomeId(pathname: string): number | null {
  const match = matchPath({ path: "/homes/:periodId/edit" }, pathname);
  const id = Number(match?.params.periodId);
  return Number.isInteger(id) && id > 0 ? id : null;
}

/** The person whose homes are shown: `?person=`, else the signed-in user's own person. */
export function selectedPerson(params: URLSearchParams, own: number | null): number | null {
  const id = Number(params.get("person"));
  return Number.isInteger(id) && id > 0 ? id : own;
}
