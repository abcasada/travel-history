import { type ChangeEvent, useRef, useState } from "react";
import { errorMessage, serverMessage } from "../api/errors";
import {
  type MediaOut,
  type TripDetailOut,
  useDeleteMedia,
  useListTripMedia,
  useSetTripCover,
  useUpdateMedia,
} from "../api/generated";
import { useMe } from "../auth/AuthGate";
import { useUnsavedInput } from "../auth/unsaved";
import { formatInZone } from "../lib/time";
import { useOnline } from "../platform/network";
import { Button, Section } from "../ui/form";
import { MutationError } from "../ui/QueryState";
import { PhotoRefused, uploadPhoto } from "../upload/chunkedUpload";
import { useInvalidateTrip } from "./cache";

/** The app serves photo files only through these endpoints (permission-checked, D-220). */
export const photoUrl = (mediaId: number, size: "thumb" | "display" = "thumb") =>
  `/api/v1/media/${mediaId}/${size}`;

const ACCEPT = "image/jpeg,image/png,image/webp,image/heic,image/heif,.heic,.heif";

type Pending = { key: number; name: string; percent: number; error?: string };

/** What a failed photo upload says to the uploader. */
export function uploadErrorMessage(error: unknown): string {
  if (error instanceof PhotoRefused) return capitalize(error.message);
  return serverMessage(error)
    ? capitalize(serverMessage(error) ?? "")
    : errorMessage(error, "trip");
}

function capitalize(text: string) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** When the photo was taken, in the zone it was taken in (D-220: an IANA zone or "+02:00"). */
export function takenLabel(photo: MediaOut): string {
  if (!photo.captured_at) return "";
  const offset = /^([+-])(\d{2}):(\d{2})$/.exec(photo.captured_tz);
  if (offset) {
    // A fixed offset from the camera: show its wall-clock time with that offset.
    const minutes = (offset[1] === "-" ? -1 : 1) * (Number(offset[2]) * 60 + Number(offset[3]));
    const local = new Date(Date.parse(photo.captured_at) + minutes * 60_000);
    const text = local.toLocaleString(undefined, {
      timeZone: "UTC",
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
    return `${text} UTC${photo.captured_tz}`;
  }
  return formatInZone(photo.captured_at, photo.captured_tz || "UTC");
}

/** Photos on a trip (basic photos, D-220): everyone who sees the trip sees them; the owner and
 * participants add their own (up to the trip's limit each) and delete them; the owner picks the
 * cover from anyone's photos. Uploads need the network: offline, adding is refused clearly. */
export function PhotosSection({ trip }: { trip: TripDetailOut }) {
  const me = useMe();
  const photos = useListTripMedia(trip.id);
  const invalidate = useInvalidateTrip();
  const remove = useDeleteMedia();
  const cover = useSetTripCover();
  const online = useOnline();
  const input = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<Pending[]>([]);
  const [viewing, setViewing] = useState<MediaOut | null>(null);
  const uploading = pending.some((p) => p.error === undefined);
  // A photo on its way would be lost by a reload (D-131).
  useUnsavedInput(uploading);
  const rows = (photos.data ?? []).filter((p) => p.source === "local");
  const mine = rows.filter((p) => p.author.id === me.id).length;
  const left = Math.max(
    0,
    trip.photo_limit_per_contributor - mine - pending.filter((p) => p.error === undefined).length,
  );

  const update = (key: number, change: Partial<Pending>) =>
    setPending((list) => list.map((p) => (p.key === key ? { ...p, ...change } : p)));

  const onFiles = async (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files ?? []);
    event.target.value = "";
    if (!files.length) return;
    const queued = files.map((file, i) => ({
      file,
      key: Date.now() + i,
      name: file.name,
      percent: 0,
    }));
    setPending((list) => [...list, ...queued.map(({ file: _, ...p }) => p)]);
    // One at a time: the server processes photos one by one anyway, and a phone's upload
    // bandwidth goes further.
    for (const { file, key } of queued) {
      try {
        await uploadPhoto(file, trip.id, ({ sentBytes, totalBytes }) =>
          update(key, { percent: Math.round((100 * sentBytes) / Math.max(totalBytes, 1)) }),
        );
        setPending((list) => list.filter((p) => p.key !== key));
        await invalidate(trip.id);
      } catch (error) {
        update(key, { error: uploadErrorMessage(error) });
      }
    }
  };

  const onDelete = (photo: MediaOut) => {
    if (!window.confirm("Delete this photo?")) return;
    remove.mutate(
      { mediaId: photo.id },
      {
        onSuccess: () => {
          setViewing(null);
          invalidate(trip.id);
        },
      },
    );
  };

  const onCover = (mediaId: number | null) =>
    cover.mutate(
      { tripId: trip.id, data: { media_id: mediaId } },
      { onSuccess: () => invalidate(trip.id) },
    );

  return (
    <Section
      title="Photos"
      actions={
        trip.access.contribute && (
          <>
            <Button
              onClick={() => input.current?.click()}
              disabled={!online || left === 0}
              aria-label="Add photos"
              title={left === 0 ? "You've added as many photos as this trip allows" : undefined}
            >
              + Photos
            </Button>
            <input
              ref={input}
              type="file"
              accept={ACCEPT}
              multiple
              hidden
              data-testid="photo-input"
              onChange={onFiles}
            />
          </>
        )
      }
    >
      {trip.access.contribute && !online && (
        <p className="mb-2 text-sm text-amber-800" role="status">
          You're offline. Photos can be added once you're back online.
        </p>
      )}
      {photos.isError && <p className="text-sm text-red-700">Couldn't load the photos.</p>}
      {rows.length === 0 && pending.length === 0 && photos.isSuccess && (
        <p className="text-sm text-slate-600">No photos yet.</p>
      )}
      {rows.length > 0 && (
        <ul
          className="grid grid-cols-3 gap-2 sm:grid-cols-4 lg:grid-cols-6"
          aria-label="Trip photos"
        >
          {rows.map((photo) => (
            <li key={photo.id} className="relative">
              <button
                type="button"
                className="block w-full"
                onClick={() => setViewing(photo)}
                aria-label={`Open photo by ${photo.author.display_name}`}
              >
                <img
                  src={photoUrl(photo.id)}
                  alt={photo.caption || `Photo by ${photo.author.display_name}`}
                  loading="lazy"
                  className="aspect-square w-full rounded object-cover"
                />
              </button>
              {trip.cover_media_id === photo.id && (
                <span className="absolute top-1 left-1 rounded bg-blue-700 px-1.5 text-xs text-white">
                  Cover
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {pending.length > 0 && (
        <ul className="mt-2 space-y-1 text-sm" aria-label="Photo uploads">
          {pending.map((p) => (
            <li key={p.key} className="flex items-center gap-2">
              <span className="min-w-0 truncate">{p.name}</span>
              {p.error === undefined ? (
                <span className="shrink-0 text-slate-500">
                  {p.percent < 100 ? `${p.percent}%` : "processing…"}
                </span>
              ) : (
                <>
                  <span className="text-red-700" role="alert">
                    {p.error}
                  </span>
                  <Button
                    variant="link"
                    onClick={() => setPending((list) => list.filter((x) => x.key !== p.key))}
                  >
                    Dismiss
                  </Button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {trip.access.contribute && (
        <p className="mt-1 text-xs text-slate-500">
          Up to {trip.photo_limit_per_contributor} photos each; {left} left for you. Location and
          camera details are removed.
        </p>
      )}
      <MutationError error={remove.error} what="photo" />
      <MutationError error={cover.error} what="trip" />
      {viewing && (
        <PhotoViewer
          // The list's copy, so a change made in the viewer shows once the list refreshes.
          photo={rows.find((p) => p.id === viewing.id) ?? viewing}
          tripId={trip.id}
          isCover={trip.cover_media_id === viewing.id}
          canCover={trip.access.set_cover}
          onCover={onCover}
          onDelete={onDelete}
          onClose={() => setViewing(null)}
        />
      )}
    </Section>
  );
}

function PhotoViewer({
  photo,
  tripId,
  isCover,
  canCover,
  onCover,
  onDelete,
  onClose,
}: {
  photo: MediaOut;
  tripId: number;
  isCover: boolean;
  canCover: boolean;
  onCover: (mediaId: number | null) => void;
  onDelete: (photo: MediaOut) => void;
  onClose: () => void;
}) {
  const taken = takenLabel(photo);
  const invalidate = useInvalidateTrip();
  const update = useUpdateMedia();
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Photo"
      className="fixed inset-0 z-50 flex flex-col bg-black/90 p-2 text-white"
      onKeyDown={(e) => e.key === "Escape" && onClose()}
    >
      <div className="flex flex-wrap items-center justify-end gap-2 pb-2 text-sm">
        <span className="mr-auto min-w-0 truncate">
          {photo.author.display_name}
          {taken && ` · ${taken}`}
        </span>
        {photo.can_edit && (
          <label className="flex items-center gap-1">
            <input
              type="checkbox"
              checked={photo.public_consent}
              disabled={update.isPending}
              onChange={(e) =>
                update.mutate(
                  { mediaId: photo.id, data: { public_consent: e.target.checked } },
                  { onSuccess: () => invalidate(tripId) },
                )
              }
            />
            May appear on a public page
          </label>
        )}
        <MutationError error={update.error} what="photo" />
        {canCover &&
          (isCover ? (
            <Button onClick={() => onCover(null)}>Remove as cover</Button>
          ) : (
            <Button onClick={() => onCover(photo.id)}>Make cover</Button>
          ))}
        {photo.can_delete && (
          <Button variant="danger" onClick={() => onDelete(photo)}>
            Delete
          </Button>
        )}
        <Button onClick={onClose} aria-label="Close photo">
          Close
        </Button>
      </div>
      <img
        src={photoUrl(photo.id, "display")}
        alt={photo.caption || `Photo by ${photo.author.display_name}`}
        className="min-h-0 flex-1 object-contain"
      />
    </div>
  );
}
