"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { MealPhoto } from "@/components/meal-photo";
import { api, problemDetail } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { CUISINES, DIETS, formatPrice } from "@/lib/catalog";
import { buttonClass, errorClass } from "@/lib/ui/styles";

type CookMeals = components["schemas"]["CookMealsOut"];
type Meal = components["schemas"]["MealCookOut"];

export default function CookMealsPage() {
  const [data, setData] = useState<CookMeals | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Bumped after a listing changes, to reload the list and the active count.
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    void api.GET("/api/v1/catalog/meals").then(({ data, error }) => {
      if (error) setError(problemDetail(error, "Could not load your meals"));
      else setData(data);
    });
  }, [version]);

  if (error && !data) {
    return (
      <p role="alert" className={errorClass}>
        {error}
      </p>
    );
  }
  if (!data) return <p className="opacity-60">Loading…</p>;

  const active = data.meals.filter((m) => m.status === "active");
  const archived = data.meals.filter((m) => m.status === "archived");
  const full = data.active_listings >= data.active_limit;

  return (
    <div className="max-w-3xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Your meals</h1>
        <Link href="/cook/meals/new" className={buttonClass}>
          New meal
        </Link>
      </div>
      <p data-testid="active-count" className={full ? "font-medium" : "opacity-80"}>
        {data.active_listings} of {data.active_limit} active
      </p>
      {full && (
        <p className="text-sm opacity-70">
          You&apos;re at the limit. Pause a listing to put another meal on sale.
        </p>
      )}
      {active.length === 0 ? (
        <p className="opacity-70">No meals yet. Add your first one.</p>
      ) : (
        <ul className="space-y-3">
          {active.map((meal) => (
            <MealRow key={meal.id} meal={meal} capReached={full} onChanged={reload} />
          ))}
        </ul>
      )}
      {archived.length > 0 && (
        <details className="space-y-2">
          <summary className="cursor-pointer opacity-70">Archived ({archived.length})</summary>
          <ul className="space-y-2 pt-2">
            {archived.map((meal) => (
              <li key={meal.id}>
                <Link href={`/cook/meals/${meal.id}`} className="underline">
                  {meal.name}
                </Link>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function MealRow({
  meal,
  capReached,
  onChanged,
}: {
  meal: Meal;
  capReached: boolean;
  onChanged: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const listing = meal.listing;
  const isActive = listing?.status === "active";

  async function toggle() {
    setBusy(true);
    setError(null);
    let failure: unknown = null;
    if (!listing) {
      const { error } = await api.POST("/api/v1/catalog/listings", {
        body: { meal_id: meal.id, activate: true },
      });
      failure = error;
    } else {
      const params = { path: { listing_id: listing.id } };
      const { error } = isActive
        ? await api.POST("/api/v1/catalog/listings/{listing_id}/pause", {
            params,
          })
        : await api.POST("/api/v1/catalog/listings/{listing_id}/activate", {
            params,
          });
      failure = error;
    }
    if (failure) setError(problemDetail(failure, "Could not change the listing"));
    await onChanged();
    setBusy(false);
  }

  return (
    <li
      className="flex flex-wrap items-center gap-4 rounded border border-black/10 p-3 dark:border-white/15"
      aria-label={meal.name}
    >
      <MealPhoto src={meal.photos[0]?.thumb_url} className="h-16 w-16" />
      <div className="min-w-0 flex-1">
        <Link href={`/cook/meals/${meal.id}`} className="font-medium underline">
          {meal.name}
        </Link>
        <p className="text-sm opacity-70">
          {CUISINES[meal.cuisine]} · {DIETS[meal.diet]} · {formatPrice(meal.price)}
        </p>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          role="switch"
          checked={isActive}
          disabled={busy || (!isActive && capReached)}
          onChange={() => void toggle()}
          aria-label={`On sale: ${meal.name}`}
        />
        <span data-testid="listing-status">
          {isActive ? "On sale" : (listing?.status ?? "Not listed")}
        </span>
      </label>
      {error && (
        <p role="alert" className={`w-full ${errorClass}`}>
          {error}
        </p>
      )}
    </li>
  );
}
