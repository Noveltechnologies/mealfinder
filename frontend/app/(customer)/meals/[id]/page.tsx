"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { MealPhoto } from "@/components/meal-photo";
import { api, problemDetail } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { ALLERGENS, CUISINES, DIETS, formatPrice } from "@/lib/catalog";
import { errorClass } from "@/lib/ui/styles";

type MealDetail = components["schemas"]["MealDetail"];

export default function MealDetailPage() {
  // useParams() isn't known when the page is prerendered, so with cacheComponents it has to
  // sit inside a Suspense boundary.
  return (
    <Suspense fallback={<p className="opacity-60">Loading…</p>}>
      <MealDetailView />
    </Suspense>
  );
}

function MealDetailView() {
  const { id } = useParams<{ id: string }>();
  const [meal, setMeal] = useState<MealDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api
      .GET("/api/v1/meals/{meal_id}", { params: { path: { meal_id: id } } })
      .then(({ data, error, response }) => {
        if (data) return setMeal(data);
        setError(
          response.status === 404
            ? "This meal isn't available right now."
            : problemDetail(error, "Could not load the meal"),
        );
      });
  }, [id]);

  const back = (
    <Link href="/meals" className="text-sm underline">
      ← All meals
    </Link>
  );
  if (error) {
    return (
      <div className="space-y-3">
        {back}
        <p role="alert" className={errorClass}>
          {error}
        </p>
      </div>
    );
  }
  if (!meal) return <p className="opacity-60">Loading…</p>;

  const [cover, ...more] = meal.photos;
  return (
    <article className="max-w-3xl space-y-6">
      {back}
      <MealPhoto src={cover?.url} alt={meal.name} className="aspect-[4/3] w-full" />
      {more.length > 0 && (
        <ul className="flex flex-wrap gap-3" aria-label="More photos">
          {more.map((photo, index) => (
            <li key={photo.url}>
              <a href={photo.url} target="_blank" rel="noreferrer">
                <MealPhoto
                  src={photo.thumb_url}
                  alt={`${meal.name}, photo ${index + 2}`}
                  className="h-24 w-24"
                />
              </a>
            </li>
          ))}
        </ul>
      )}
      <div className="space-y-2">
        <h1 className="text-3xl font-semibold">{meal.name}</h1>
        <p className="opacity-70">
          by <span data-testid="cook-name">{meal.cook_name}</span>
        </p>
        <p className="text-xl font-medium">{formatPrice(meal.price)}</p>
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1 text-sm">
        <dt className="opacity-70">Cuisine</dt>
        <dd>{CUISINES[meal.cuisine]}</dd>
        <dt className="opacity-70">Diet</dt>
        <dd>{DIETS[meal.diet]}</dd>
        <dt className="opacity-70">Allergens</dt>
        <dd>
          {meal.allergens.length
            ? meal.allergens.map((a) => ALLERGENS[a]).join(", ")
            : "None declared"}
        </dd>
      </dl>
      {meal.description && <p className="whitespace-pre-line">{meal.description}</p>}
    </article>
  );
}
