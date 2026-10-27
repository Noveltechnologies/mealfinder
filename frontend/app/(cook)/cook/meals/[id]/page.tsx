"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState, type ChangeEvent } from "react";

import { MealPhoto } from "@/components/meal-photo";
import { api, problemDetail } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { isPhotoType } from "@/lib/catalog";
import { errorClass, secondaryButtonClass } from "@/lib/ui/styles";

import { MealForm, type MealFields } from "../meal-form";

type Meal = components["schemas"]["MealCookOut"];

const MAX_PHOTOS = 5;
const MAX_BYTES = 5 * 1024 * 1024;
const POLL_MS = 1500;

function failureMessage(error: string | null): string {
  switch (error) {
    case "too_large":
      return "That photo was over 5 MB.";
    case "unsupported_type":
    case "invalid_image":
      return "That file isn't a readable JPEG, PNG or WebP photo.";
    default:
      return "That photo couldn't be added. Try uploading it again.";
  }
}

export default function EditMealPage() {
  const { id } = useParams<{ id: string }>();
  const [meal, setMeal] = useState<Meal | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api
      .GET("/api/v1/catalog/meals/{meal_id}", {
        params: { path: { meal_id: id } },
      })
      .then(({ data, error }) => {
        if (error) setError(problemDetail(error, "Could not load the meal"));
        else setMeal(data);
      });
  }, [id]);

  if (error) {
    return (
      <p role="alert" className={errorClass}>
        {error}
      </p>
    );
  }
  if (!meal) return <p className="opacity-60">Loading…</p>;

  async function save(fields: MealFields): Promise<string | null> {
    const { data, error } = await api.PATCH("/api/v1/catalog/meals/{meal_id}", {
      params: { path: { meal_id: id } },
      body: fields,
    });
    if (error) return problemDetail(error, "Could not save the meal");
    setMeal(data);
    return null;
  }

  return (
    <div className="max-w-2xl space-y-10">
      <div className="space-y-1">
        <Link href="/cook/meals" className="text-sm underline">
          ← Your meals
        </Link>
        <h1 className="text-2xl font-semibold">{meal.name}</h1>
        <p className="text-sm opacity-70" data-testid="meal-listing">
          {meal.status === "archived"
            ? "Archived"
            : meal.listing
              ? `Listing: ${meal.listing.status}`
              : "Not listed yet. Put it on sale from Your meals."}
        </p>
      </div>
      <Photos meal={meal} onChange={setMeal} />
      <section className="space-y-4">
        <h2 className="text-lg font-medium">Details</h2>
        <MealForm key={meal.updated_at} meal={meal} submitLabel="Save" onSubmit={save} />
      </section>
      <ArchiveToggle meal={meal} onChange={setMeal} />
    </div>
  );
}

function Photos({ meal, onChange }: { meal: Meal; onChange: (meal: Meal) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const params = { path: { meal_id: meal.id } };
  const processing = meal.pending_photos.filter((p) => p.status === "pending").length;

  // Photos are re-encoded in the background; check back until none is still processing.
  useEffect(() => {
    if (processing === 0) return;
    const timer = setTimeout(() => {
      void api
        .GET("/api/v1/catalog/meals/{meal_id}", { params: { path: { meal_id: meal.id } } })
        .then(({ data }) => data && onChange(data));
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [meal, processing, onChange]);

  async function upload(file: File): Promise<string | null> {
    if (!isPhotoType(file.type)) return "Choose a JPEG, PNG or WebP photo.";
    if (file.size > MAX_BYTES) return `Photos can be at most ${MAX_BYTES / (1024 * 1024)} MB.`;

    const started = await api.POST("/api/v1/catalog/meals/{meal_id}/photos/uploads", {
      params,
      body: { content_type: file.type, size_bytes: file.size },
    });
    if (started.error) return problemDetail(started.error, "Could not start the upload");
    const { url, method, headers, upload_id } = started.data;

    // Straight to storage: the file never passes through our API. The URL is signed for
    // exactly this file's type and size.
    const stored = await fetch(url, { method, headers, body: file });
    if (!stored.ok) return "The upload was refused. Check the file is a photo under 5 MB.";

    const done = await api.POST("/api/v1/catalog/meals/{meal_id}/photos", {
      params,
      body: { upload_id },
    });
    if (done.error) return problemDetail(done.error, "Could not add the photo");
    onChange(done.data);
    return null;
  }

  async function chosen(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setBusy(true);
    setError(null);
    setError(await upload(file));
    setBusy(false);
  }

  async function remove(photoId: string) {
    setBusy(true);
    setError(null);
    const { data, error } = await api.DELETE("/api/v1/catalog/meals/{meal_id}/photos/{photo_id}", {
      params: { path: { meal_id: meal.id, photo_id: photoId } },
    });
    setBusy(false);
    if (error) return setError(problemDetail(error, "Could not remove the photo"));
    onChange(data);
  }

  return (
    <section className="space-y-3" aria-label="Photos">
      <h2 className="text-lg font-medium">Photos</h2>
      <p className="text-sm opacity-70">
        Up to {MAX_PHOTOS} photos, JPEG, PNG or WebP, 5 MB each. We remove location and camera
        details from every photo.
      </p>
      {meal.photos.length > 0 && (
        <ul className="flex flex-wrap gap-3">
          {meal.photos.map((photo, index) => (
            <li key={photo.id} className="space-y-1">
              <MealPhoto src={photo.thumb_url} alt={`Photo ${index + 1}`} className="h-28 w-28" />
              <button
                className={secondaryButtonClass}
                disabled={busy}
                onClick={() => void remove(photo.id)}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {meal.pending_photos.length > 0 && (
        <ul className="space-y-2" aria-label="Photos in progress">
          {meal.pending_photos.map((pending) => (
            <li key={pending.id} className="flex items-center gap-3 text-sm">
              {pending.status === "pending" ? (
                <span role="status">Processing photo…</span>
              ) : (
                <>
                  <span className={errorClass}>{failureMessage(pending.error)}</span>
                  <button
                    className={secondaryButtonClass}
                    disabled={busy}
                    onClick={() => void remove(pending.id)}
                  >
                    Dismiss
                  </button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      {meal.photos.length + processing < MAX_PHOTOS && (
        <label className={`${secondaryButtonClass} inline-block cursor-pointer`}>
          {busy ? "Uploading…" : "Add photo"}
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            className="sr-only"
            disabled={busy}
            onChange={(e) => void chosen(e)}
          />
        </label>
      )}
      {error && (
        <p role="alert" className={errorClass}>
          {error}
        </p>
      )}
    </section>
  );
}

function ArchiveToggle({ meal, onChange }: { meal: Meal; onChange: (meal: Meal) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const archived = meal.status === "archived";

  async function toggle() {
    setBusy(true);
    setError(null);
    const { data, error } = await api.PATCH("/api/v1/catalog/meals/{meal_id}", {
      params: { path: { meal_id: meal.id } },
      body: { status: archived ? "active" : "archived" },
    });
    setBusy(false);
    if (error) return setError(problemDetail(error, "Could not change the meal"));
    onChange(data);
  }

  return (
    <section className="space-y-2">
      <h2 className="text-lg font-medium">{archived ? "Archived" : "Archive"}</h2>
      <p className="text-sm opacity-70">
        {archived
          ? "This meal is hidden and can't be sold. Restore it to list it again."
          : "Archiving takes the meal off sale and hides it from your list."}
      </p>
      <button className={secondaryButtonClass} disabled={busy} onClick={() => void toggle()}>
        {archived ? "Restore meal" : "Archive meal"}
      </button>
      {error && (
        <p role="alert" className={errorClass}>
          {error}
        </p>
      )}
    </section>
  );
}
