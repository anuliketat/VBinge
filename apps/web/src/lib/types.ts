import type { components } from "./api-types";

export type TitleCard = components["schemas"]["TitleCard"];
export type TitleOut = components["schemas"]["TitleOut"];
export type SearchOut = components["schemas"]["SearchOut"];
export type ProfileOut = components["schemas"]["ProfileOut"];

export type AvailabilityItem = {
  provider_key: string;
  provider: string;
  access_type: string;
  label: string;
  freshness: string;
  checked_hours_ago: number;
  counts_as_available: boolean;
  on_my_services: boolean;
  new_to_ott: boolean;
};
export type Availability = { status: string; checked_hours_ago: number | null; items: AvailabilityItem[] };

export const PROVIDERS: Record<string, string> = {
  NETFLIX: "Netflix",
  PRIME_VIDEO: "Prime Video",
  ZEE5: "ZEE5",
  APPLE_TV_PLUS: "Apple TV+",
  JIOHOTSTAR: "JioHotstar",
};
