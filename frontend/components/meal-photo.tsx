/* eslint-disable @next/next/no-img-element -- see below */
/**
 * A meal photo from object storage, or a blank tile when there is none. Plain <img>: the
 * server already re-encodes every photo to WebP at display sizes, so Next's optimizer would
 * only add a hop.
 */
export function MealPhoto({
  src,
  alt = "",
  className = "",
}: {
  src: string | null | undefined;
  alt?: string;
  className?: string;
}) {
  if (!src) {
    return <div className={`rounded bg-black/5 dark:bg-white/10 ${className}`} aria-hidden />;
  }
  return <img src={src} alt={alt} className={`rounded object-cover ${className}`} />;
}
