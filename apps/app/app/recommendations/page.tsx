import { redirect } from "next/navigation";

/** Old address, kept for bookmarks and links in emails: recommendations live under Opportunities. */
export default function RecommendationsPage() {
  redirect("/optimization");
}
