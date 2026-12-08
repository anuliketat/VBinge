import Link from "next/link";
import type { Availability, TitleCard } from "@/lib/types";
import { AvailabilityBadge } from "./AvailabilityBadge";

export function TitleList({ titles }: { titles: TitleCard[] }) {
  return (
    <ul className="mt-4 flex flex-col gap-3">
      {titles.map((t) => (
        <li key={t.id} className="rounded border border-neutral-300 p-3 dark:border-neutral-700">
          <Link href={`/titles/${t.id}`} className="font-medium underline">
            {t.title}
          </Link>
          <span className="ml-2 text-sm text-neutral-600 dark:text-neutral-400">
            {t.media_type === "SERIES" ? "Series" : "Movie"}
            {t.year ? ` · ${t.year}` : ""}
            {t.original_language ? ` · ${t.original_language}` : ""}
            {t.watch_state ? ` · ${t.watch_state.replace("_", " ").toLowerCase()}` : ""}
          </span>
          <AvailabilityBadge availability={t.availability as unknown as Availability} />
        </li>
      ))}
    </ul>
  );
}
