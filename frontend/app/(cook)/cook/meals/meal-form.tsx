"use client";

import { useState, type FormEvent } from "react";

import type { components } from "@/lib/api/schema";
import {
  ALLERGENS,
  CUISINES,
  DIETS,
  options,
  type Allergen,
  type Cuisine,
  type Diet,
} from "@/lib/catalog";
import { buttonClass, errorClass, inputClass } from "@/lib/ui/styles";

export type MealFields = components["schemas"]["MealCreate"];
type Meal = components["schemas"]["MealCookOut"];

/** The meal's own fields, for both creating and editing. Photos are managed separately. */
export function MealForm({
  meal,
  submitLabel,
  onSubmit,
}: {
  meal?: Meal;
  submitLabel: string;
  /** Returns an error message, or null on success. */
  onSubmit: (fields: MealFields) => Promise<string | null>;
}) {
  const [name, setName] = useState(meal?.name ?? "");
  const [description, setDescription] = useState(meal?.description ?? "");
  const [cuisine, setCuisine] = useState<Cuisine>(meal?.cuisine ?? "andhra");
  const [diet, setDiet] = useState<Diet>(meal?.diet ?? "veg");
  const [allergens, setAllergens] = useState<Allergen[]>(meal?.allergens ?? []);
  const [price, setPrice] = useState(meal?.price ?? "");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  function toggleAllergen(allergen: Allergen) {
    setAllergens((current) =>
      current.includes(allergen) ? current.filter((a) => a !== allergen) : [...current, allergen],
    );
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    const error = await onSubmit({
      name,
      description: description || null,
      cuisine,
      diet,
      allergens,
      price,
    });
    setBusy(false);
    setMessage(error ? { ok: false, text: error } : { ok: true, text: "Saved" });
  }

  return (
    <form className="space-y-4" onSubmit={submit} aria-label="Meal details">
      <label className="block space-y-1">
        <span className="text-sm">Name</span>
        <input
          className={inputClass}
          value={name}
          onChange={(e) => setName(e.target.value)}
          minLength={2}
          maxLength={120}
          required
        />
      </label>
      <label className="block space-y-1">
        <span className="text-sm">Description (optional)</span>
        <textarea
          className={inputClass}
          rows={3}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          maxLength={2000}
        />
      </label>
      <div className="grid gap-4 sm:grid-cols-3">
        <label className="block space-y-1">
          <span className="text-sm">Cuisine</span>
          <select
            className={inputClass}
            value={cuisine}
            onChange={(e) => setCuisine(e.target.value as Cuisine)}
          >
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
            onChange={(e) => setDiet(e.target.value as Diet)}
          >
            {options(DIETS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="block space-y-1">
          <span className="text-sm">Price (₹)</span>
          <input
            className={inputClass}
            inputMode="decimal"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            pattern="\d{1,6}(\.\d{1,2})?"
            title="A price in rupees, like 180 or 249.50"
            required
          />
        </label>
      </div>
      <fieldset className="space-y-2">
        <legend className="text-sm">Contains allergens</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {options(ALLERGENS).map(([value, label]) => (
            <label key={value} className="flex items-center gap-1.5 text-sm">
              <input
                type="checkbox"
                checked={allergens.includes(value)}
                onChange={() => toggleAllergen(value)}
              />
              {label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex items-center gap-3">
        <button className={buttonClass} disabled={busy}>
          {submitLabel}
        </button>
        {message && (
          <p role={message.ok ? "status" : "alert"} className={message.ok ? "text-sm" : errorClass}>
            {message.text}
          </p>
        )}
      </div>
    </form>
  );
}
