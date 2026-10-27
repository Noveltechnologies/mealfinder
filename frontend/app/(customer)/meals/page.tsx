"use client";

import Link from "next/link";
import { useEffect, useState, type FormEvent } from "react";

import { MealPhoto } from "@/components/meal-photo";
import { api, problemDetail } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { CUISINES, DIETS, formatPrice, options, type Cuisine, type Diet } from "@/lib/catalog";
import { errorClass, inputClass, secondaryButtonClass } from "@/lib/ui/styles";

type MealPage = components["schemas"]["MealPage"];

const PAGE_SIZE = 20;

export default function MealsPage() {
  const [cuisine, setCuisine] = useState<Cuisine | "">("");
  const [diet, setDiet] = useState<Diet | "">("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState(""); // the search actually applied, on submit
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<MealPage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const query = {
      ...(cuisine && { cuisine }),
      ...(diet && { diet }),
      ...(q && { q }),
      limit: PAGE_SIZE,
      offset,
    };
    void api.GET("/api/v1/meals", { params: { query } }).then(({ data, error }) => {
      setError(error ? problemDetail(error, "Could not load meals") : null);
      if (data) setPage(data);
    });
  }, [cuisine, diet, q, offset]);

  function applySearch(event: FormEvent) {
    event.preventDefault();
    setOffset(0);
    setQ(search.trim());
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Meals near you</h1>
      <form
        className="flex flex-wrap items-end gap-3"
        onSubmit={applySearch}
        role="search"
        aria-label="Filter meals"
      >
        <label className="block flex-1 space-y-1">
          <span className="text-sm">Search</span>
          <input
            className={inputClass}
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Biryani, dosa, thali…"
            maxLength={80}
          />
        </label>
        <label className="block space-y-1">
          <span className="text-sm">Cuisine</span>
          <select
            className={inputClass}
            value={cuisine}
            onChange={(e) => {
              setOffset(0);
              setCuisine(e.target.value as Cuisine | "");
            }}
          >
            <option value="">Any</option>
            {options(CUISINES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="block space-y-1">
          <span className="text-sm">Diet</span>
          <select
            className={inputClass}
            value={diet}
            onChange={(e) => {
              setOffset(0);
              setDiet(e.target.value as Diet | "");
            }}
          >
            <option value="">Any</option>
            {options(DIETS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <button className={secondaryButtonClass}>Search</button>
      </form>

      {error && (
        <p role="alert" className={errorClass}>
          {error}
        </p>
      )}
      {page === null ? (
        <p className="opacity-60">Loading…</p>
      ) : page.items.length === 0 ? (
        <p className="opacity-70">No meals match. Try another filter.</p>
      ) : (
        <>
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Meals">
            {page.items.map((meal) => (
              <li key={meal.id}>
                <Link
                  href={`/meals/${meal.id}`}
                  className="block space-y-2 rounded border border-black/10 p-3 hover:bg-black/5 dark:border-white/15 dark:hover:bg-white/5"
                >
                  <MealPhoto src={meal.thumb_url} className="aspect-[4/3] w-full" />
                  <p className="font-medium">{meal.name}</p>
                  <p className="text-sm opacity-70">
                    {meal.cook_name} · {CUISINES[meal.cuisine]} · {DIETS[meal.diet]}
                  </p>
                  <p className="font-medium">{formatPrice(meal.price)}</p>
                </Link>
              </li>
            ))}
          </ul>
          <div className="flex items-center gap-3 text-sm">
            <button
              className={secondaryButtonClass}
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
            >
              Previous
            </button>
            <span className="opacity-70">
              {offset + 1}–{offset + page.items.length} of {page.total}
            </span>
            <button
              className={secondaryButtonClass}
              disabled={offset + page.items.length >= page.total}
              onClick={() => setOffset(offset + PAGE_SIZE)}
            >
              Next
            </button>
          </div>
        </>
      )}
    </div>
  );
}
