"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { BrandMark } from "@/components/brand-mark";
import { useSession } from "@/components/providers";
import { ErrorState } from "@/components/ui/feedback";

export default function HomePage() {
  const router = useRouter();
  const { me, loading, error, refresh } = useSession();

  useEffect(() => {
    if (loading) return;
    if (me) {
      router.replace("/today");
      return;
    }
    if (error?.status === 401) router.replace("/login");
  }, [me, loading, error, router]);

  if (error && error.status !== 401 && !me) {
    return (
      <main className="grid min-h-screen place-items-center px-4">
        <div className="w-full max-w-md space-y-4">
          <div className="flex justify-center">
            <BrandMark size={44} />
          </div>
          <ErrorState error={error} title="暂时无法连接 Frontier Signal Radar" onRetry={() => void refresh()} />
        </div>
      </main>
    );
  }

  return (
    <main className="grid min-h-screen place-items-center bg-background px-6">
      <div className="flex flex-col items-center gap-4" role="status" aria-live="polite">
        <div className="radar-orbit size-16">
          <BrandMark size={44} />
        </div>
        <p className="text-sm text-muted-foreground">正在进入工作台…</p>
      </div>
    </main>
  );
}
