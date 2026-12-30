"use client";

import type { ReactNode } from "react";
import { useSession } from "@/components/providers";
import { AccessDenied, LoadingState } from "@/components/ui/feedback";

export default function AdminLayout({ children }: { children: ReactNode }) {
  const { me, loading, canAdmin, refresh, error } = useSession();

  if (!me && loading) {
    return <LoadingState label="正在确认管理权限…" rows={4} />;
  }
  if (!me) return null;
  if (!canAdmin) {
    return (
      <AccessDenied
        title="内容不可用或无权访问"
        description="管理端仅对系统管理员与审计员开放。如需访问，请联系组织管理员。"
      />
    );
  }
  if (error) {
    return (
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">权限状态刷新失败，以下管理操作可能不可用。</p>
        <button type="button" onClick={() => void refresh()} className="link text-sm">重试</button>
      </div>
    );
  }
  return <>{children}</>;
}
