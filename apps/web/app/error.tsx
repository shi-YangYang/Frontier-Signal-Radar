"use client";

import Link from "next/link";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { buttonClass } from "@/lib/ui";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <main className="grid min-h-[70vh] place-items-center px-6 py-16">
      <div className="w-full max-w-lg rounded-2xl border border-border bg-card p-8 text-center shadow-sm">
        <div className="mx-auto mb-5 grid size-12 place-items-center rounded-full bg-destructive/10 text-destructive">
          <AlertTriangle className="size-5" aria-hidden="true" />
        </div>
        <h1 className="text-xl font-semibold">页面暂时无法加载</h1>
        {error.digest ? (
          <p className="mt-3 font-mono text-xs text-muted-foreground">
            追踪编号：{error.digest}
          </p>
        ) : null}
        <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
          <Button onClick={reset}>
            <RotateCcw className="size-4" aria-hidden="true" />
            重新加载
          </Button>
          <Link href="/today" className={buttonClass("secondary", "md")}>
            返回今日
          </Link>
        </div>
      </div>
    </main>
  );
}
