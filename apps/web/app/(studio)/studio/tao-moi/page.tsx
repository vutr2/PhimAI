import type { Metadata } from "next";

import { CreateProjectForm } from "@/components/client/create-project-form";
import { PageHeader } from "@/components/ui";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";

export const metadata: Metadata = { title: "Tạo phim mới" };

export default async function NewProjectPage() {
  const source = await getAuthorizedDataSource();
  if (!source) return null;
  const [fee, balance] = await Promise.all([
    source.preproductionEstimate(),
    source.getCreditBalance(),
  ]);
  return (
    <>
      <PageHeader
        overline="Dự án mới"
        title="Tạo phim mới"
        description="Mô tả câu chuyện của bạn. Bạn sẽ duyệt kịch bản và báo giá trước khi sản xuất."
      />
      <CreateProjectForm preproductionFee={fee} available={balance.available} />
    </>
  );
}
