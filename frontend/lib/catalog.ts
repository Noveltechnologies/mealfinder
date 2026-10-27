import type { components } from "@/lib/api/schema";

export type Cuisine = components["schemas"]["Cuisine"];
export type Diet = components["schemas"]["Diet"];
export type Allergen = components["schemas"]["Allergen"];

export const CUISINES: Record<Cuisine, string> = {
  andhra: "Andhra",
  telangana: "Telangana",
  hyderabadi: "Hyderabadi",
  south_indian: "South Indian",
  north_indian: "North Indian",
  chettinad: "Chettinad",
  kerala: "Kerala",
  bengali: "Bengali",
  gujarati: "Gujarati",
  indo_chinese: "Indo-Chinese",
  continental: "Continental",
  other: "Other",
};

export const DIETS: Record<Diet, string> = {
  veg: "Veg",
  non_veg: "Non-veg",
  vegan: "Vegan",
  jain: "Jain",
};

export const ALLERGENS: Record<Allergen, string> = {
  gluten: "Gluten",
  crustacean: "Crustacean",
  egg: "Egg",
  fish: "Fish",
  peanut: "Peanut",
  soy: "Soy",
  milk: "Milk",
  tree_nut: "Tree nuts",
  sesame: "Sesame",
  mustard: "Mustard",
  sulphite: "Sulphite",
};

export function options<K extends string>(labels: Record<K, string>): [K, string][] {
  return Object.entries(labels) as [K, string][];
}

const rupees = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
});

/** Prices arrive as decimal strings ("249.00") so no precision is lost on the way. */
export function formatPrice(price: string): string {
  return rupees.format(Number(price));
}

// The browser-side check mirrors the server's; the server re-checks every upload regardless.
export const PHOTO_TYPES = ["image/jpeg", "image/png", "image/webp"] as const;
export type PhotoType = (typeof PHOTO_TYPES)[number];

export function isPhotoType(type: string): type is PhotoType {
  return (PHOTO_TYPES as readonly string[]).includes(type);
}
