import type { Availability } from "@/lib/types";

const hours = (h: number | null) => (h === null ? "" : h < 1 ? "checked under 1 h ago" : `checked ${Math.round(h)} h ago`);

/** Text + icon, never colour alone. Never says "streaming now" unless a fresh check says so. */
export function AvailabilityBadge({ availability }: { availability: Availability }) {
  const { status, items, checked_hours_ago } = availability;
  const live = items.filter((i) => i.counts_as_available);
  const names = live.map((i) => `${i.provider}${i.on_my_services ? " ✔ yours" : ""}`).join(", ");
  let icon = "?";
  let text = "Availability unknown";
  if (status === "STREAMING_NOW") {
    icon = "▶";
    text = `Streaming now on ${names} (${hours(Math.min(...live.map((i) => i.checked_hours_ago)))})`;
  } else if (status === "NEEDS_RECHECK") {
    icon = "⟳";
    text = "Availability needs recheck";
  } else if (status === "NOT_STREAMING") {
    icon = "–";
    text = `Not on your services ${hours(checked_hours_ago)}`;
  } else if (status === "RENT_OR_BUY_ONLY") {
    icon = "₹";
    text = "Only available to rent or buy";
  }
  const isNew = live.some((i) => i.new_to_ott);
  return (
    <p className="text-sm">
      <span aria-hidden="true" className="mr-1">{icon}</span>
      <span>{text}</span>
      {isNew && <strong className="ml-2 rounded border border-current px-1 text-xs">New to OTT</strong>}
    </p>
  );
}
