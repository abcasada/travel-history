/** The trip page per role (item 33, D-300): the owner, a participant Member, a participant Viewer,
 * a family member who wasn't on the trip, and the Admin see exactly the controls their
 * permissions block (`access`) and the rows' own flags allow, and an explanation for the rest.
 * The flags below are what the API sends each of them for the same trip (the backend's
 * tests/permissions/test_trip_access.py checks the API side). */
import { screen, within } from "@testing-library/react";
import type { MeOut, TripAccessOut, TripDetailOut } from "../api/generated";
import { ME } from "../test/fetch";
import { renderAt } from "../test/render";
import { ACCESS, EMPTY_MAP, makeDetail, makeLeg, makeParticipant } from "../test/trips";

const OWNER = { id: 2, display_name: "Synthetic Owner" };
const MEMBER = { id: 1, display_name: "Synthetic Member" };

type Role = "owner" | "participant" | "viewer" | "other" | "admin";

// Who the caller is: account id and person id (the owner is person 6, the member 7, the
// viewer 9; the other family member and the Admin have people who aren't on the trip).
const CALLER: Record<Role, { me: MeOut; access: TripAccessOut }> = {
  owner: {
    me: { ...ME, id: 2, display_name: "Synthetic Owner", person_id: 6 },
    access: ACCESS.owner,
  },
  participant: { me: { ...ME, person_id: 7 }, access: ACCESS.participant },
  viewer: {
    me: { ...ME, id: 3, display_name: "Synthetic Viewer", role: "viewer", person_id: 9 },
    access: ACCESS.viewer,
  },
  other: {
    me: { ...ME, id: 4, display_name: "Synthetic Cousin", person_id: 11 },
    access: ACCESS.other,
  },
  admin: {
    me: { ...ME, id: 5, display_name: "Synthetic Admin", role: "admin", person_id: 12 },
    access: ACCESS.admin,
  },
};

/** The same trip as the API shows it to `role`. */
function tripFor(role: Role): TripDetailOut {
  const { access } = CALLER[role];
  const core = access.edit; // core legs: core editors
  return makeDetail({
    owner: OWNER,
    is_owner: role === "owner",
    access,
    participants: [
      makeParticipant(6, "Synthetic Owner", {
        is_me: role === "owner",
        can_set_consent: role === "owner",
      }),
      makeParticipant(7, "Synthetic Member", {
        is_me: role === "participant",
        can_set_consent: role === "participant",
      }),
      makeParticipant(9, "Synthetic Viewer", {
        is_me: role === "viewer",
        can_set_consent: role === "viewer",
      }),
    ],
    legs: [
      makeLeg({
        id: 200,
        author: OWNER,
        origin_label: "Synthetic Home",
        destination_label: "Synthetic Lake",
        participant_ids: [6, 7, 9],
        can_edit: core,
        can_delete: core,
      }),
      makeLeg({
        id: 201,
        sequence: 2,
        author: MEMBER,
        is_contribution: true,
        participant_scope: "author",
        origin_label: "Synthetic Lake",
        destination_label: "Synthetic Cabin",
        participant_ids: [7],
        // Only its author edits it; the owner deletes it only once the author left (Q-16).
        can_edit: role === "participant",
        can_delete: role === "participant",
      }),
    ],
  });
}

function note(id: number, author: typeof OWNER, mine: boolean) {
  return {
    id,
    trip_id: 10,
    author,
    public_consent: false,
    created_at: "2024-05-04T10:00:00Z",
    updated_at: "2024-05-04T10:00:00Z",
    body: `Synthetic: a note by ${author.display_name}`,
    can_edit: mine,
    can_delete: mine,
  };
}

function render(role: Role) {
  const trip = tripFor(role);
  const myId = CALLER[role].me.id;
  return renderAt(
    "/trips/10",
    [
      { path: "/api/v1/trips/map", body: EMPTY_MAP },
      { path: "/api/v1/trips/10", body: trip },
      { path: "/api/v1/trips/10/tags", body: [] },
      { path: "/api/v1/tags", body: [] },
      { path: "/api/v1/trips/10/media", body: [] },
      {
        path: "/api/v1/trips/10/notes",
        body: [note(50, OWNER, myId === OWNER.id), note(51, MEMBER, myId === MEMBER.id)],
      },
    ],
    CALLER[role].me,
  );
}

// What each role is offered on the page.
const OFFERED: Record<
  Role,
  {
    editTrip: boolean;
    deleteTrip: boolean;
    editWhoWent: boolean;
    addNote: boolean;
    addPhotos: boolean;
    tagBox: boolean;
    addMyLeg: boolean;
    editMyLeg: boolean;
    iWasOn: boolean;
    consentFor: string | null;
    editableNoteBy: string | null;
    note: RegExp | null;
  }
> = {
  owner: {
    editTrip: true,
    deleteTrip: true,
    editWhoWent: true,
    addNote: true,
    addPhotos: true,
    tagBox: true,
    addMyLeg: false, // the owner adds core legs on the edit page
    editMyLeg: false,
    iWasOn: true,
    consentFor: "Synthetic Owner",
    editableNoteBy: "Synthetic Owner",
    note: null,
  },
  participant: {
    editTrip: false,
    deleteTrip: false,
    editWhoWent: false,
    addNote: true,
    addPhotos: true,
    tagBox: true,
    addMyLeg: true,
    editMyLeg: true,
    iWasOn: true,
    consentFor: "Synthetic Member",
    editableNoteBy: "Synthetic Member",
    note: null,
  },
  viewer: {
    editTrip: false,
    deleteTrip: false,
    editWhoWent: false,
    addNote: false,
    addPhotos: false,
    tagBox: false,
    addMyLeg: false,
    editMyLeg: false,
    iWasOn: false,
    consentFor: "Synthetic Viewer", // a privacy choice about themselves, Viewers included
    editableNoteBy: null,
    note: /Viewers don't add notes, photos, legs or tags/,
  },
  other: {
    editTrip: false,
    deleteTrip: false,
    editWhoWent: false,
    addNote: false,
    addPhotos: false,
    tagBox: false,
    addMyLeg: false,
    editMyLeg: false,
    iWasOn: false,
    consentFor: null,
    editableNoteBy: null,
    note: /You weren't on this trip.*ask Synthetic Owner to add you to Who went/,
  },
  admin: {
    editTrip: true,
    deleteTrip: false,
    editWhoWent: true,
    addNote: false,
    addPhotos: false,
    tagBox: false,
    addMyLeg: false,
    editMyLeg: false,
    iWasOn: true,
    consentFor: null,
    editableNoteBy: null,
    note: /As the Admin you can edit its details/,
  },
};

const ROLES = Object.keys(OFFERED) as Role[];

test.each(ROLES)("the trip page as the %s shows exactly their controls", async (role) => {
  const want = OFFERED[role];
  render(role);
  await screen.findByRole("heading", { name: "Synthetic lake weekend" });
  const present = (el: HTMLElement | null) => el !== null;

  expect(present(screen.queryByRole("link", { name: "Edit" }))).toBe(want.editTrip);
  expect(present(screen.queryByRole("button", { name: "Delete" }))).toBe(want.deleteTrip);
  expect(present(screen.queryByRole("button", { name: "Edit who went" }))).toBe(want.editWhoWent);
  expect(present(screen.queryByRole("button", { name: "Add photos" }))).toBe(want.addPhotos);
  expect(present(screen.queryByLabelText("Tag name"))).toBe(want.tagBox);
  expect(present(screen.queryByRole("button", { name: "Add my leg" }))).toBe(want.addMyLeg);
  expect(present(screen.queryByLabelText(/^I was on Drive Synthetic Home/))).toBe(want.iWasOn);

  // The core leg is never edited on the trip page; the participant's own leg only by them.
  expect(screen.queryByRole("button", { name: /^Edit Drive Synthetic Home/ })).toBeNull();
  expect(present(screen.queryByRole("button", { name: /^Edit Drive Synthetic Lake/ }))).toBe(
    want.editMyLeg,
  );
  expect(present(screen.queryByRole("button", { name: /^Delete Drive Synthetic Lake/ }))).toBe(
    want.editMyLeg,
  );
  // Attribution: the participant's leg says who added it, to everyone.
  expect(screen.getByText(/added by Synthetic Member/)).toBeInTheDocument();

  // Consent: only the caller's own chip has the switch.
  const switches = screen.queryAllByLabelText(/may appear on public pages$/);
  expect(switches.map((s) => s.getAttribute("aria-label"))).toEqual(
    want.consentFor ? [`${want.consentFor} may appear on public pages`] : [],
  );

  // Notes: everyone reads both and sees who wrote them; only the author's own has Edit.
  const notes = screen.getByRole("region", { name: "Notes" });
  await within(notes).findByText("Synthetic: a note by Synthetic Member");
  expect(within(notes).getByText("Synthetic: a note by Synthetic Owner")).toBeInTheDocument();
  expect(present(within(notes).queryByRole("button", { name: "Add note" }))).toBe(want.addNote);
  const editable = within(notes)
    .queryAllByRole("button", { name: /^Edit note by / })
    .map((b) => b.getAttribute("aria-label"));
  expect(editable).toEqual(want.editableNoteBy ? [`Edit note by ${want.editableNoteBy}`] : []);

  // The explanation for what isn't offered.
  const explained = screen.queryByRole("note");
  if (want.note) expect(explained).toHaveTextContent(want.note);
  else expect(explained).toBeNull();
});

test("a Viewer who owns a trip is told why it can't be changed", async () => {
  renderAt(
    "/trips/10",
    [
      { path: "/api/v1/trips/map", body: EMPTY_MAP },
      {
        path: "/api/v1/trips/10",
        body: makeDetail({ is_owner: true, access: ACCESS.viewer, needs_review: true }),
      },
      { path: "/api/v1/trips/10/tags", body: [] },
      { path: "/api/v1/trips/10/notes", body: [] },
      { path: "/api/v1/trips/10/media", body: [] },
    ],
    CALLER.viewer.me,
  );
  expect(await screen.findByRole("note")).toHaveTextContent(
    /You made this trip, but Viewers can't change trips/,
  );
  expect(screen.queryByRole("link", { name: "Edit" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  // The review flags are an owner's who may import; a Viewer can't resolve them.
  expect(screen.queryByRole("link", { name: "Review the changes" })).toBeNull();
});
