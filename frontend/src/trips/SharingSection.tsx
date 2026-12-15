import { useId, useState } from "react";
import {
  type MediaOut,
  type PublicPreviewOut,
  type TripDetailOut,
  type TripSharingOut,
  useGetPublicPreview,
  useGetPublicProfile,
  useListTripMedia,
  useSetPublicPhotos,
  useSetPublicProfile,
  useSetTripSharing,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { formatDateRange } from "../lib/time";
import { personLabel } from "../people/label";
import { Button, inputClass, Section } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { useInvalidateTrip } from "./cache";
import { MODE_LABELS } from "./labels";

type Mode = TripSharingOut["mode"];

export const MODE_CHOICES: { value: Mode; label: string; hint: string }[] = [
  { value: "off", label: "Not public", hint: "Only the people who can see it in the app." },
  {
    value: "unlisted",
    label: "Anyone with the link",
    hint: "An unguessable address; search engines are asked not to list it.",
  },
  {
    value: "listed",
    label: "On my public profile",
    hint: "Listed on your profile page while it's on, and reachable by its link.",
  },
];

/** The trip's public page (items 38 and 39, D-420, D-440): whether it is shared and how, whether
 * stops show times, who agreed to appear on it, which photos it may show, one's public profile
 * (name, bio, picture, indexing) and a preview of exactly what it will show. Core editors see
 * it (the Admin read-only); only the owner changes it (`sharing.can_change`). */
export function SharingSection({ trip }: { trip: TripDetailOut }) {
  const sharing = trip.sharing;
  const [previewing, setPreviewing] = useState(false);
  if (!sharing) return null;
  return (
    <Section
      title="Public sharing"
      actions={
        <Button onClick={() => setPreviewing(!previewing)} aria-expanded={previewing}>
          {previewing ? "Hide preview" : "Preview"}
        </Button>
      }
    >
      <SharingState sharing={sharing} />
      {sharing.can_change && <SharingForm trip={trip} sharing={sharing} />}
      {!sharing.can_change && sharing.can_withdraw && sharing.mode !== "off" && (
        <Withdraw trip={trip} />
      )}
      <Consents trip={trip} />
      {sharing.can_change && <PublicPhotos trip={trip} />}
      {previewing && <PublicPreview tripId={trip.id} />}
    </Section>
  );
}

function SharingState({ sharing }: { sharing: TripSharingOut }) {
  const [copied, setCopied] = useState(false);
  const url = sharing.path ? new URL(sharing.path, window.location.origin).href : null;
  const copy = async () => {
    if (!url) return;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="mb-2 space-y-1 text-sm">
      {!sharing.available && (
        <p className="text-amber-800">Public sharing is turned off on this server.</p>
      )}
      {sharing.unprotected_homes > 0 && (
        <p className="text-amber-800" role="alert">
          {sharing.unprotected_homes === 1
            ? "1 home of people on this trip has no map pin"
            : `${sharing.unprotected_homes} homes of people on this trip have no map pin`}
          , so the routes can't be kept away from it. Nothing is published until every home has a
          pin (on the Homes page).
        </p>
      )}
      {sharing.mode === "off" ? (
        <p>Not public.</p>
      ) : (
        <p>
          {sharing.mode === "listed" ? "On your public profile and by link: " : "By link: "}
          {url && (
            <a
              className="break-all text-blue-700 underline"
              href={url}
              target="_blank"
              rel="noreferrer"
            >
              {url}
            </a>
          )}{" "}
          <Button variant="link" onClick={copy}>
            {copied ? "Copied" : "Copy link"}
          </Button>
        </p>
      )}
      {sharing.mode !== "off" && (
        <p className="text-slate-600">
          {sharing.failed
            ? "The last update failed, so the page is down until it's fixed."
            : sharing.unprotected_homes > 0
              ? "The page is down until every home has a map pin."
              : sharing.pending
                ? "Updating the public page…"
                : sharing.published_at
                  ? `Public page updated ${new Date(sharing.published_at).toLocaleString()}.`
                  : "Not published yet."}
        </p>
      )}
      <p className="text-xs text-slate-500">
        The public page shows the title, dates, your description, the routes (cut at least{" "}
        {sharing.radius_m >= 1000 ? `${sharing.radius_m / 1000} km` : `${sharing.radius_m} m`}{" "}
        around everyone's pinned homes, a little further at random), stops by town, and only the
        names, notes, legs and photos of people who agreed. Dates only unless you tick times; never
        addresses, private notes, vehicles or raw history.
      </p>
    </div>
  );
}

function SharingForm({ trip, sharing }: { trip: TripDetailOut; sharing: TripSharingOut }) {
  const [mode, setMode] = useState<Mode>(sharing.mode);
  const [description, setDescription] = useState(sharing.description);
  const [showTimes, setShowTimes] = useState(sharing.show_times);
  const set = useSetTripSharing();
  const invalidate = useInvalidateTrip();
  const name = useId();
  const changed =
    mode !== sharing.mode ||
    description !== sharing.description ||
    showTimes !== sharing.show_times;
  const save = (data: {
    mode?: Mode;
    description?: string;
    show_times?: boolean;
    new_link?: boolean;
  }) => set.mutate({ tripId: trip.id, data }, { onSuccess: () => invalidate(trip.id) });
  return (
    <form
      className="mb-3 space-y-2 rounded border p-3 text-sm"
      aria-label="Sharing settings"
      onSubmit={(e) => {
        e.preventDefault();
        save({
          mode,
          description,
          ...(showTimes !== sharing.show_times && { show_times: showTimes }),
        });
      }}
    >
      <fieldset className="space-y-1">
        <legend className="font-medium">Who can see this trip's public page</legend>
        {MODE_CHOICES.map((choice) => (
          <label key={choice.value} className="flex items-start gap-2">
            <input
              type="radio"
              name={name}
              value={choice.value}
              checked={mode === choice.value}
              disabled={choice.value !== "off" && !sharing.available}
              onChange={() => setMode(choice.value)}
            />
            <span>
              {choice.label} <span className="text-slate-500">— {choice.hint}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {mode === "off" && sharing.mode !== "off" && (
        <p className="text-xs text-slate-600">
          The page comes down at once; the trip stays visible to the family (change that on the edit
          page).
        </p>
      )}
      {((mode !== "off" && sharing.mode === "off") ||
        (mode === "unlisted" && sharing.mode === "listed")) && (
        <p className="text-xs text-slate-600">
          The page gets a new link: any link you gave out before stops working.
        </p>
      )}
      <label className="block">
        <span className="font-medium">Description on the public page</span>
        <textarea
          className={inputClass}
          rows={3}
          maxLength={4000}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          checked={showTimes}
          onChange={(e) => setShowTimes(e.target.checked)}
        />
        <span>
          Show times as well as dates{" "}
          <span className="text-slate-500">
            — each stop's local arrival and departure time. Off: dates only.
          </span>
        </span>
      </label>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" variant="primary" disabled={!changed || set.isPending}>
          Save sharing
        </Button>
        {sharing.mode !== "off" && (
          <Button
            disabled={set.isPending}
            onClick={() =>
              window.confirm("Make a new link? The old one stops working.") &&
              save({ new_link: true })
            }
          >
            Make a new link
          </Button>
        )}
      </div>
      <MutationError error={set.error} what="sharing" />
      {mode === "listed" && <ProfileForm tripId={trip.id} />}
    </form>
  );
}

/** The owner who may no longer share (a Viewer now) may still take the page down (D-450). */
function Withdraw({ trip }: { trip: TripDetailOut }) {
  const set = useSetTripSharing();
  const invalidate = useInvalidateTrip();
  return (
    <div className="mb-3 space-y-1 text-sm">
      <Button
        disabled={set.isPending}
        onClick={() =>
          window.confirm("Take the public page down? The trip stays visible to the family.") &&
          set.mutate(
            { tripId: trip.id, data: { mode: "off" } },
            { onSuccess: () => invalidate(trip.id) },
          )
        }
      >
        Take the page down
      </Button>
      <MutationError error={set.error} what="sharing" />
    </div>
  );
}

/** One's own public profile, needed for "On my public profile" to show anywhere: its address,
 * name, a few words, a picture (one of your own photos on this trip, or the current one) and
 * whether search engines may list it (D-440). */
function ProfileForm({ tripId }: { tripId: number }) {
  const me = useMe();
  const profile = useGetPublicProfile();
  const photos = useListTripMedia(tripId);
  const set = useSetPublicProfile();
  const [slug, setSlug] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState<string | null>(null);
  const [bio, setBio] = useState<string | null>(null);
  const [avatar, setAvatar] = useState<number | null | undefined>(undefined);
  const [indexing, setIndexing] = useState<boolean | null>(null);
  const pictureName = useId();
  if (!profile.data) return null;
  const current = profile.data;
  const slugValue = slug ?? current.slug;
  const nameValue = displayName ?? current.display_name;
  const bioValue = bio ?? current.bio;
  const avatarValue = avatar === undefined ? current.avatar_media_id : avatar;
  const indexingValue = indexing ?? current.allow_indexing;
  const own = (photos.data ?? []).filter(
    (m: MediaOut) => m.source === "local" && m.author.id === me.id,
  );
  const pictures = [
    ...(current.avatar_media_id !== null && !own.some((m) => m.id === current.avatar_media_id)
      ? [{ id: current.avatar_media_id, label: "Your current picture" }]
      : []),
    ...own.map((m) => ({ id: m.id, label: "One of your photos on this trip" })),
  ];
  const save = (enabled: boolean) =>
    set.mutate(
      {
        data: {
          enabled,
          slug: slugValue,
          display_name: nameValue,
          bio: bioValue,
          avatar_media_id: avatarValue,
          allow_indexing: indexingValue,
        },
      },
      { onSuccess: () => profile.refetch() },
    );
  return (
    <fieldset className="space-y-2 rounded bg-slate-50 p-2" aria-label="Public profile">
      <p>
        {current.enabled && current.path
          ? `Your public profile is on at ${current.path}.`
          : "Your public profile is off: listed trips show only by link until you turn it on."}
      </p>
      <label className="block">
        <span>Profile address (/u/…)</span>
        <input
          className={inputClass}
          value={slugValue}
          maxLength={40}
          onChange={(e) => setSlug(e.target.value)}
        />
      </label>
      <label className="block">
        <span>Name on the profile</span>
        <input
          className={inputClass}
          value={nameValue}
          maxLength={150}
          onChange={(e) => setDisplayName(e.target.value)}
        />
      </label>
      <label className="block">
        <span>A few words about you</span>
        <textarea
          className={inputClass}
          rows={2}
          maxLength={1000}
          value={bioValue}
          onChange={(e) => setBio(e.target.value)}
        />
      </label>
      <fieldset aria-label="Profile picture">
        <legend>Profile picture</legend>
        <ul className="flex flex-wrap gap-2">
          <li className="w-24 text-xs">
            <label className="flex items-center gap-1">
              <input
                type="radio"
                name={pictureName}
                checked={avatarValue === null}
                onChange={() => setAvatar(null)}
              />
              None
            </label>
          </li>
          {pictures.map((p) => (
            <li key={p.id} className="w-24 text-xs">
              <img
                src={`/api/v1/media/${p.id}/thumb`}
                alt={p.label}
                className="h-16 w-16 rounded-full object-cover"
              />
              <label className="flex items-center gap-1">
                <input
                  type="radio"
                  name={pictureName}
                  checked={avatarValue === p.id}
                  onChange={() => setAvatar(p.id)}
                />
                Use
              </label>
            </li>
          ))}
        </ul>
        <p className="text-xs text-slate-500">
          Only your own photos; the profile shows the photo's small copy, without its location or
          camera details.
        </p>
      </fieldset>
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          checked={indexingValue}
          onChange={(e) => setIndexing(e.target.checked)}
        />
        <span>
          Let search engines list my profile and its trips{" "}
          <span className="text-slate-500">
            — off: they are asked not to. Trips shared only by link are never listed.
          </span>
        </span>
      </label>
      <div className="flex gap-2">
        <Button disabled={set.isPending} onClick={() => save(true)}>
          {current.enabled ? "Save profile" : "Turn the profile on"}
        </Button>
        {current.enabled && (
          <Button disabled={set.isPending} onClick={() => save(false)}>
            Turn it off
          </Button>
        )}
      </div>
      <MutationError error={set.error} what="profile" />
    </fieldset>
  );
}

function Consents({ trip }: { trip: TripDetailOut }) {
  const people = trip.participants;
  if (people.length === 0) return null;
  return (
    <div className="mb-2 text-sm">
      <p className="font-medium">Who agreed to appear</p>
      <ul aria-label="Public consent" className="space-y-0.5">
        {people.map((p) => (
          <li key={p.person.id}>
            {personLabel(p.person)}:{" "}
            {p.public_consent ? (
              <span className="text-green-800">agreed</span>
            ) : p.on_trip ? (
              <span className="text-slate-600">
                hasn't agreed (their name, notes, photos and own legs are left out)
              </span>
            ) : (
              <span className="text-slate-600">only on some legs, so never named</span>
            )}
          </li>
        ))}
      </ul>
      <p className="text-xs text-slate-500">
        Each person decides for themselves on this page; for someone without an account, the person
        who manages them does.
      </p>
    </div>
  );
}

function PublicPhotos({ trip }: { trip: TripDetailOut }) {
  const photos = useListTripMedia(trip.id);
  const set = useSetPublicPhotos();
  const invalidate = useInvalidateTrip();
  const rows = (photos.data ?? []).filter((m: MediaOut) => m.source === "local");
  if (rows.length === 0) return null;
  const picked = rows.filter((m) => m.public_selected).map((m) => m.id);
  const toggle = (id: number, on: boolean) =>
    set.mutate(
      {
        tripId: trip.id,
        data: { media_ids: on ? [...picked, id] : picked.filter((p) => p !== id) },
      },
      { onSuccess: () => invalidate(trip.id) },
    );
  return (
    <div className="mb-2 text-sm">
      <p className="font-medium">Photos for the public page</p>
      <ul aria-label="Public photos" className="flex flex-wrap gap-2">
        {rows.map((m) => (
          <li key={m.id} className="w-28 text-xs">
            <img
              src={`/api/v1/media/${m.id}/thumb`}
              alt={`By ${m.author.display_name}`}
              className="h-20 w-28 rounded object-cover"
            />
            <label className="flex items-center gap-1">
              <input
                type="checkbox"
                checked={m.public_selected}
                disabled={set.isPending}
                onChange={(e) => toggle(m.id, e.target.checked)}
              />
              Show
            </label>
            {!m.public_consent && (
              <span className="text-slate-500">{m.author.display_name} hasn't agreed</span>
            )}
          </li>
        ))}
      </ul>
      <MutationError error={set.error} what="photos" />
    </div>
  );
}

export function PublicPreview({ tripId }: { tripId: number }) {
  const preview = useGetPublicPreview(tripId);
  if (preview.isPending) return <p className="text-sm text-slate-600">Loading the preview…</p>;
  if (preview.isError || !preview.data)
    return <p className="text-sm text-red-700">Couldn't load the preview.</p>;
  const p = preview.data;
  return (
    <article aria-label="Public page preview" className="mt-3 rounded border-2 border-dashed p-3">
      <p className="mb-2 text-xs uppercase tracking-wide text-slate-500">
        Preview: exactly what the public page shows
      </p>
      <h4 className="text-lg font-semibold">{p.title}</h4>
      <p className="text-sm text-slate-600">
        {formatDateRange(p.start_date, p.end_date)}
        {p.participants.length > 0 && ` · with ${p.participants.join(", ")}`}
      </p>
      {p.description && <p className="mt-1 whitespace-pre-wrap text-sm">{p.description}</p>}
      <PreviewMap preview={p} />
      <p className="text-xs text-slate-500">
        {p.legs.length} of {p.legs_total} legs, {p.stops.length} of {p.stops_total} stops,{" "}
        {p.notes.length} of {p.notes_total} notes and {p.media.length} of {p.photos_total} photos
        are shown. Routes are cut {p.radius_m} m around homes.
        {p.attribution.length > 0 && ` ${p.attribution.join(" ")}`}
      </p>
      {p.stops.length > 0 && (
        <ol aria-label="Public stops" className="mt-2 list-decimal pl-5 text-sm">
          {p.stops.map((s, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: stops repeat; the order is the key
            <li key={i}>
              {s.label}
              {s.date && (
                <span className="text-slate-500">
                  {" "}
                  {s.date}
                  {s.arrive_time && ` ${s.arrive_time}`}
                  {s.depart_time && s.depart_time !== s.arrive_time && `\u2013${s.depart_time}`}
                </span>
              )}
            </li>
          ))}
        </ol>
      )}
      {p.media.length > 0 && (
        <ul aria-label="Public photos preview" className="mt-2 flex flex-wrap gap-2">
          {p.media.map((m) => (
            <li key={m.media_id}>
              <img
                src={`/api/v1/media/${m.media_id}/thumb`}
                alt="Shown on the public page"
                className="h-20 rounded"
              />
            </li>
          ))}
        </ul>
      )}
      {p.notes.map((n, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: notes have no id on the public page
        <blockquote key={i} className="mt-2 border-l-4 pl-3 text-sm">
          <p className="whitespace-pre-wrap">{n.body}</p>
          {n.author && <p className="text-xs text-slate-500">— {n.author}</p>}
        </blockquote>
      ))}
    </article>
  );
}

const WIDTH = 400;
const HEIGHT = 250;

/** The published lines, drawn like the public page draws them (no tiles). */
export function PreviewMap({ preview }: { preview: PublicPreviewOut }) {
  const coords = (preview.geometry?.coordinates ?? []) as number[][][];
  if (coords.length === 0)
    return <p className="my-2 text-sm text-slate-600">No route is shown on the public page.</p>;
  const project = ([lon, lat]: number[]) => [
    lon ?? 0,
    (Math.log(Math.tan(Math.PI / 4 + ((lat ?? 0) * Math.PI) / 360)) * 180) / Math.PI,
  ];
  const lines = coords.map((line) => line.map(project));
  const xs = lines.flat().map((p) => p[0] ?? 0);
  const ys = lines.flat().map((p) => p[1] ?? 0);
  const [minX, maxX, minY, maxY] = [
    Math.min(...xs),
    Math.max(...xs),
    Math.min(...ys),
    Math.max(...ys),
  ];
  const scale = Math.min(
    (WIDTH - 20) / Math.max(maxX - minX, 1e-6),
    (HEIGHT - 20) / Math.max(maxY - minY, 1e-6),
  );
  const point = (p: number[]) =>
    `${(10 + ((p[0] ?? 0) - minX) * scale).toFixed(1)} ${(10 + (maxY - (p[1] ?? 0)) * scale).toFixed(1)}`;
  return (
    <svg
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label="Public route map"
      className="my-2 w-full max-w-md rounded bg-slate-100"
    >
      {preview.legs.map((leg) => (
        <path
          key={`${leg.first}-${leg.mode}`}
          d={lines
            .slice(leg.first, leg.first + leg.count)
            .map((line) => `M ${line.map(point).join(" L ")}`)
            .join(" ")}
          fill="none"
          stroke={leg.mode === "flight" ? "#7c3aed" : "#2563eb"}
          strokeWidth={2}
          strokeDasharray={leg.mode === "flight" ? "6 4" : undefined}
        >
          <title>{MODE_LABELS[leg.mode as keyof typeof MODE_LABELS] ?? leg.mode}</title>
        </path>
      ))}
    </svg>
  );
}
