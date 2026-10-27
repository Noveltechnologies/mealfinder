import Link from "next/link";

import { buttonClass } from "@/lib/ui/styles";

export default function HomePage() {
  return (
    <section className="space-y-4">
      <h1 className="text-3xl font-semibold">Find a home-cooked meal near you</h1>
      <p className="opacity-70">Browse meals from local cooks and get them delivered.</p>
      <Link href="/meals" className={`${buttonClass} inline-block`}>
        Browse meals
      </Link>
    </section>
  );
}
