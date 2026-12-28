"use client";

import { useState } from "react";
import { ReviewCard } from "@/components/review";
import { Empty, Loading, Page, ProjectFilter } from "@/components/ui";
import { useApi } from "@/lib/api";
import type { Review } from "@/lib/types";

export default function ReviewsPage() {
  const [project, setProject] = useState("");
  const reviews = useApi<Review[]>(`/reviews${project ? `?project_id=${project}` : ""}`);
  return (
    <Page title="Code reviews" about="Every change is read by an agent that did not write it." actions={<ProjectFilter value={project} onChange={setProject} />}>
      <Loading of={reviews} />
      {reviews.data?.length === 0 && <Empty>No review has been made yet.</Empty>}
      <div className="space-y-4">{reviews.data?.map((r) => <ReviewCard key={r.id} review={r} />)}</div>
    </Page>
  );
}
