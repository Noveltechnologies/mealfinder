"use client";

import { useRouter } from "next/navigation";

import { api, problemDetail } from "@/lib/api/client";

import { MealForm, type MealFields } from "../meal-form";

export default function NewMealPage() {
  const router = useRouter();

  async function create(fields: MealFields): Promise<string | null> {
    const { data, error } = await api.POST("/api/v1/catalog/meals", {
      body: fields,
    });
    if (error) return problemDetail(error, "Could not create the meal");
    // Photos are added on the meal's own page, which needs the meal to exist.
    router.push(`/cook/meals/${data.id}`);
    return null;
  }

  return (
    <div className="max-w-2xl space-y-6">
      <h1 className="text-2xl font-semibold">New meal</h1>
      <MealForm submitLabel="Create meal" onSubmit={create} />
    </div>
  );
}
