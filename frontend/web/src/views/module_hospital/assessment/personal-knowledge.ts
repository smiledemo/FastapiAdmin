import { api } from "../archive/intake";
import type { BusinessType } from "./types";

export const personalKnowledgePath = "/assessments/personal-knowledge";
export type KnowledgeFilters = {
  q: string;
  business_type: BusinessType | null;
  project_id: number | null;
};
export type KnowledgeProject = { id: number; title: string; business_type: BusinessType };
export type KnowledgePublication = {
  id: number;
  title: string;
  project_id: number;
  project_title: string;
  business_type: BusinessType;
  round_id: number;
  node_id: number;
  review_due: string;
  published_at: string;
  favorite_id: number | null;
  source: {
    title: string;
    version_id: number;
    version_no: number;
    location?: { page_label?: string } | null;
  };
};
export type Favorite = { id: number; entry: KnowledgePublication | null };
export type Subscription = { id: number; project: KnowledgeProject | null };
export type SavedSearch = { id: number; name: string; filters: KnowledgeFilters };

export async function toggleKnowledgeFavorite(entry: { id: number; favorite_id?: number | null }) {
  if (entry.favorite_id) {
    await removeKnowledgePreference("favorites", entry.favorite_id);
    return null;
  }
  return (
    await api<{ id: number }>(personalKnowledgePath + "/favorites/entries/" + entry.id, {
      method: "put",
    })
  ).id;
}

export function subscribeKnowledge(projectId: number) {
  return api<{ id: number }>(personalKnowledgePath + "/subscriptions/projects/" + projectId, {
    method: "put",
  });
}

export function removeKnowledgePreference(
  kind: "favorites" | "subscriptions" | "searches",
  id: number
) {
  return api(personalKnowledgePath + "/" + kind + "/" + id, { method: "delete" });
}
